"""Read-only Polygon JSON-RPC client (owner decision 2026-11-27, see CLAUDE.md).

JSON-RPC is carried by HTTP POST even for pure reads, so it cannot live in http.py (GET only). This module is
therefore deliberately tiny and hard-limited:

  * Only four read methods can be called. Anything else raises ForbiddenMethod BEFORE any network I/O.
  * Only the endpoint in the POLYGON_RPC_URL environment variable (or an explicit constructor argument) is used.
    https only, no user:password in the URL, no redirects. Free endpoints often put an access token in the URL
    path: that token is never logged or written to disk (see redact()).
  * No signing, no keys, no wallet, no eth_sendRawTransaction, no state change of any kind.
  * eth_call is NOT on the method list. The one exception (owner brief 2026-12-08, Protocol V2 settlement) is
    contract_read(): view functions named in CONTRACT_READS, on those exact contracts only, with fixed argument shapes,
    at a numbered block, with no sender, value or gas field. See reports/vike_replay_readiness/.
  * Pacing and a byte budget like http.py. 403, 429 and 451 are never routed around.

ASSUMPTION (unverified until a probe is run): the chosen endpoint serves eth_getLogs over block ranges of the
size requested. Providers differ; free tiers often cap the range. Range errors are surfaced, not worked around.
"""
from __future__ import annotations

import os
import logging
import json
import threading
import time
from urllib.parse import urlsplit

import httpx

ALLOWED_METHODS = frozenset({"eth_blockNumber", "eth_getLogs", "eth_getBlockByNumber", "eth_getTransactionReceipt"})


class ForbiddenMethod(RuntimeError):
    pass


class RpcNotConfigured(RuntimeError):
    pass


class RpcRefused(RuntimeError):
    pass


class RpcReverted(RuntimeError):
    """A contract view call that the contract itself rejected (for example an array index that does not exist)."""


# Polymarket Protocol V2 on Polygon (proxy addresses). Read 2026-12-08 from docs.polymarket.com/resources/contracts and
# github.com/Polymarket/polymarket-v2-external at 741f8bb (README); the module routing is re-checked on chain by every run.
POSITION_MANAGER = "0x006f54f7f9a22e0000cc2ab60031000000ae9fef"
BINARY_MODULE = "0x1000008dd9001b968442c1000017eae6e0da00ba"
NEGRISK_MODULE = "0x200000900045e3b6259600682756002200028933"
NOMINAL_AMOUNT = 1_000_000          # one share; getPayout of it is the result numerator itself

# (contract, signature) -> checks on the integer arguments. Anything not listed is refused before any I/O.
CONTRACT_READS = {
    (POSITION_MANAGER, "getPayout(uint256,uint256)"): (lambda a: 0 <= a < 2 ** 256, lambda a: a == NOMINAL_AMOUNT),
    (POSITION_MANAGER, "moduleById(uint256)"): (lambda a: a in (1, 2),),
    # ConditionId is bytes31: left-aligned in its word, so the low byte of the word is zero.
    (BINARY_MODULE, "getResult(bytes31)"): (lambda a: 0 <= a < 2 ** 256 and a & 0xff == 0 and a >> 248 == 1,),
    (NEGRISK_MODULE, "getResult(bytes31)"): (lambda a: 0 <= a < 2 ** 256 and a & 0xff == 0 and a >> 248 == 2,),
    # The public mapping getter: tells a directly stored result from one that getResult derives from sibling outcomes.
    (BINARY_MODULE, "result(bytes31,uint256)"): (lambda a: 0 <= a < 2 ** 256 and a & 0xff == 0 and a >> 248 == 1, lambda a: a in (0, 1)),
    (NEGRISK_MODULE, "result(bytes31,uint256)"): (lambda a: 0 <= a < 2 ** 256 and a & 0xff == 0 and a >> 248 == 2, lambda a: a in (0, 1)),
}


class _RpcLogFilter(logging.Filter):
    """Hide an endpoint in httpx request logs, which otherwise include the full URL at INFO."""
    def __init__(self, url, label):
        super().__init__()
        self.url, self.label = url, label

    def filter(self, record):
        if isinstance(record.msg, str):
            record.msg = record.msg.replace(self.url, self.label)
        if isinstance(record.args, tuple):
            record.args = tuple(str(a).replace(self.url, self.label) if self.url in str(a) else a for a in record.args)
        return True


def _is_revert(data) -> bool:
    try:
        error = json.loads(data).get("error")
        return isinstance(error, dict) and (error.get("code") == 3 or "revert" in str(error.get("message", "")).lower())
    except (ValueError, AttributeError):
        return False


def redact(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.hostname}/<redacted>" if p.path not in ("", "/") else f"{p.scheme}://{p.hostname}"


def endpoint_from_env() -> str:
    url = os.environ.get("POLYGON_RPC_URL", "").strip()
    if not url:
        from pathlib import Path
        path = Path(".env")
        if path.is_file():
            for line in path.read_text().splitlines():
                key, sep, value = line.partition("=")
                if sep and key.strip() == "POLYGON_RPC_URL":
                    url = value.strip().strip("\"'")
                    break
    if not url:
        raise RpcNotConfigured("POLYGON_RPC_URL is not set. The blockchain channel is optional; see .env.example.")
    return url


class RpcClient:
    def __init__(self, url: str | None = None, requests_per_second: float = 5.0,
                 transport: httpx.BaseTransport | None = None, max_download_bytes: int = 200_000_000,
                 max_response_bytes: int = 16_000_000):
        url = url or endpoint_from_env()
        p = urlsplit(url)
        if p.scheme != "https":
            raise ValueError("RPC endpoint must be https")
        if p.username or p.password:
            raise ValueError("credentials in the RPC URL are forbidden")
        self._url = url
        self.label = redact(url)
        self._log_filter = _RpcLogFilter(url, self.label)
        logging.getLogger("httpx").addFilter(self._log_filter)
        self._client = httpx.Client(transport=transport, timeout=httpx.Timeout(30.0, connect=10.0),
                                    follow_redirects=False, headers={"User-Agent": "appl-research/0.1 (read-only)"})
        self._min_interval = 1.0 / requests_per_second
        self._next = 0.0
        self._lock = threading.Lock()
        self._body_lock = threading.Lock()
        self._id = 0
        self.bytes_downloaded = 0
        self.requests_made = 0
        self.max_download_bytes = max_download_bytes
        self.max_response_bytes = max_response_bytes
        self.interrupted_reserve_bytes = 0

    def call(self, method: str, params: list | None = None):
        if method not in ALLOWED_METHODS:                 # refusal happens before any I/O
            raise ForbiddenMethod(f"{method} is not on the read-only allowlist {sorted(ALLOWED_METHODS)}")
        return self._send(method, params or [])

    def contract_read(self, contract: str, signature: str, args: list, block: int) -> str:
        """One allowlisted view function at a numbered block. Returns the raw hex answer; RpcReverted if the contract refuses."""
        key = (str(contract).lower(), signature)
        checks = CONTRACT_READS.get(key)
        if checks is None:
            raise ForbiddenMethod(f"contract read not on the allowlist: {signature}")
        if (len(args) != len(checks) or any(not isinstance(a, int) or isinstance(a, bool) or not ok(a) for a, ok in zip(args, checks))
                or not isinstance(block, int) or isinstance(block, bool) or block <= 0):
            raise ForbiddenMethod(f"arguments outside the allowed shape for {signature}")
        data = "0x" + keccak256(signature.encode())[:4].hex() + "".join(f"{a:064x}" for a in args)
        return self._send("eth_call", [{"to": key[0], "data": data}, hex(block)])

    def _send(self, method: str, params: list):
        """Transport only. Reached from call() and contract_read(), which do the refusing."""
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self._min_interval
            self._id += 1
            rid = self._id
        if slot > now:
            time.sleep(slot - now)
        body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}
        try:
            with self._body_lock:
                with self._lock:
                    if self.bytes_downloaded >= self.max_download_bytes:
                        raise RuntimeError('RPC download budget exceeded')
                with self._client.stream('POST', self._url, json=body) as r:
                    with self._lock: self.requests_made += 1
                    data=bytearray()
                    for chunk in r.iter_bytes(chunk_size=16384):
                        with self._lock:
                            self.bytes_downloaded += len(chunk)
                            over=self.bytes_downloaded > self.max_download_bytes
                        if over: raise RuntimeError('RPC download budget exceeded')
                        if len(data)+len(chunk)>self.max_response_bytes:
                            raise RuntimeError('RPC response body limit exceeded')
                        data.extend(chunk)
        except httpx.HTTPError:
            with self._lock:
                self.bytes_downloaded += 16384
                self.interrupted_reserve_bytes += 16384
            raise RuntimeError(f"RPC transport error from {self.label}") from None
        except KeyboardInterrupt:
            with self._lock:
                self.bytes_downloaded += 16384
                self.interrupted_reserve_bytes += 16384
            raise
        if r.status_code in (401, 403, 410, 429, 451):
            raise RpcRefused(f"HTTP {r.status_code} from {self.label}. Not retried, not bypassed.")
        if method == "eth_call" and _is_revert(data):       # some endpoints answer 400, others 200
            raise RpcReverted(f"the contract rejected the view call ({self.label})")
        if r.is_error or r.is_redirect:
            try:
                detail = json.loads(data).get('error', {})
                message = str(detail.get('message', '')) if isinstance(detail, dict) else ''
            except (ValueError, AttributeError):
                message = ''
            message = message.replace(self._url, self.label)
            # Providers may echo path or query credentials without the full URL.
            endpoint = urlsplit(self._url)
            for secret in [*endpoint.path.split('/'), *endpoint.query.replace('=', '&').split('&')]:
                if len(secret) >= 8:
                    message = message.replace(secret, '<redacted>')
            message = message[:300]
            raise RuntimeError(f"RPC HTTP {r.status_code} from {self.label}: {message}")
        try:
            doc = json.loads(data)
        except ValueError:
            raise RuntimeError(f"Invalid RPC response from {self.label}") from None
        if "error" in doc:
            raise RuntimeError(f"RPC returned an error from {self.label}")
        return doc["result"]

    def close(self) -> None:
        self._client.close()
        logging.getLogger("httpx").removeFilter(self._log_filter)


# ---- decoding helpers (pure functions; no network) ---------------------------------------------------------

def hex_to_int(x: str) -> int:
    return int(x, 16)


def topic_address(topic: str) -> str:
    return "0x" + topic[-40:]


# Event signatures of the exchange at 0xE111180000d2663C0091e4f400237545B87B996B (docs.polymarket.com/resources/contracts,
# read 2026-11-27). The layouts below were VERIFIED on live receipts on 2026-11-27: the keccak256 of each signature equals
# the topic0 seen in real logs of recent Polymarket trades (see docs/api_verification.md). They are NOT assumed to hold
# for older exchange versions: historical receipts could not be fetched from the free endpoint (pruned).
ORDER_FILLED_V2_SIG = "OrderFilled(bytes32,address,address,uint8,uint256,uint256,uint256,uint256,bytes32,bytes32)"
ORDERS_MATCHED_V2_SIG = "OrdersMatched(bytes32,address,uint8,uint256,uint256,uint256)"
FEE_CHARGED_SIG = "FeeCharged(address,uint256)"
ORDER_FILLED_V1_SIG = "OrderFilled(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"   # old layout, unverified here
EXCHANGE_ADDRESS = "0xe111180000d2663c0091e4f400237545b87b996b"


def _words(data: str) -> list[int]:
    d = data[2:]
    return [int(d[i:i + 64], 16) for i in range(0, len(d), 64)]


def decode_order_filled(log: dict) -> dict:
    """event OrderFilled(bytes32 indexed orderHash, address indexed maker, address indexed taker, uint8 side,
    uint256 tokenId, uint256 makerAmountFilled, uint256 takerAmountFilled, uint256 fee, bytes32 builder, bytes32 metadata).
    Amounts are in 6-decimal units (USDC-like collateral and shares)."""
    t, w = log["topics"], _words(log["data"])
    if len(t) != 4 or len(w) != 7:
        raise ValueError("unexpected OrderFilled layout")
    return {"order_hash": t[1], "maker": topic_address(t[2]), "taker": topic_address(t[3]), "side": w[0], "token_id": w[1],
            "maker_amount": w[2], "taker_amount": w[3], "fee": w[4], "block_number": hex_to_int(log["blockNumber"]),
            "log_index": hex_to_int(log["logIndex"]), "tx_hash": log["transactionHash"], "address": log["address"].lower()}


def decode_orders_matched(log: dict) -> dict:
    """event OrdersMatched(bytes32 indexed takerOrderHash, address indexed takerOrderMaker, uint8 side, uint256 tokenId,
    uint256 makerAmountFilled, uint256 takerAmountFilled)."""
    t, w = log["topics"], _words(log["data"])
    if len(t) != 3 or len(w) != 4:
        raise ValueError("unexpected OrdersMatched layout")
    return {"taker_order_hash": t[1], "taker": topic_address(t[2]), "side": w[0], "token_id": w[1], "maker_amount": w[2],
            "taker_amount": w[3], "log_index": hex_to_int(log["logIndex"]), "tx_hash": log["transactionHash"]}


def _rotl(x, n):
    return ((x << n) & (2 ** 64 - 1)) | (x >> (64 - n))


_RC = [0x0000000000000001, 0x0000000000008082, 0x800000000000808A, 0x8000000080008000, 0x000000000000808B,
       0x0000000080000001, 0x8000000080008081, 0x8000000000008009, 0x000000000000008A, 0x0000000000000088,
       0x0000000080008009, 0x000000008000000A, 0x000000008000808B, 0x800000000000008B, 0x8000000000008089,
       0x8000000000008003, 0x8000000000008002, 0x8000000000000080, 0x000000000000800A, 0x800000008000000A,
       0x8000000080008081, 0x8000000000008080, 0x0000000080000001, 0x8000000080008008]
_ROT = [[0, 36, 3, 41, 18], [1, 44, 10, 45, 2], [62, 6, 43, 15, 61], [28, 55, 25, 21, 56], [27, 20, 39, 8, 14]]


def keccak256(data: bytes) -> bytes:
    """Original Keccak-256 (Ethereum padding 0x01, not NIST SHA3). Used only to derive event topic hashes."""
    rate = 136
    msg = bytearray(data) + b"\x01"
    msg += b"\x00" * ((-len(msg)) % rate)
    msg[-1] |= 0x80
    A = [[0] * 5 for _ in range(5)]
    for off in range(0, len(msg), rate):
        for i in range(rate // 8):
            A[i % 5][i // 5] ^= int.from_bytes(msg[off + 8 * i: off + 8 * i + 8], "little")
        for rnd in range(24):
            C = [A[x][0] ^ A[x][1] ^ A[x][2] ^ A[x][3] ^ A[x][4] for x in range(5)]
            D = [C[(x - 1) % 5] ^ _rotl(C[(x + 1) % 5], 1) for x in range(5)]
            A = [[A[x][y] ^ D[x] for y in range(5)] for x in range(5)]
            B = [[0] * 5 for _ in range(5)]
            for x in range(5):
                for y in range(5):
                    B[y][(2 * x + 3 * y) % 5] = _rotl(A[x][y], _ROT[x][y])
            A = [[B[x][y] ^ ((~B[(x + 1) % 5][y]) & B[(x + 2) % 5][y]) for y in range(5)] for x in range(5)]
            A[0][0] ^= _RC[rnd]
    out = b"".join(A[i % 5][i // 5].to_bytes(8, "little") for i in range(4))
    return out


def topic0(signature: str) -> str:
    return "0x" + keccak256(signature.encode()).hex()




# ---- V3.1: exchange registry and V1 layout decoders (pure functions; no network) ----------------------------------------------
# DOCUMENTED (docs.polymarket.com/resources/contracts, read 2026-11-27): CTF Exchange 0xE111180000d2663C0091e4f400237545B87B996B,
# Neg Risk CTF Exchange 0xe2222d279d744050d28e00520010520000310F59, "ExchangeV3 Poly v2" 0xe3333700cA9d93003F00f0F71f8515005F6c00Aa
# (the exchange of the second position system, PositionManager). The docs list CURRENT addresses only.
# The earlier CTF Exchange address and v1 event layouts are documented in the archived official repository:
# https://github.com/Polymarket/ctf-exchange and src/exchange/interfaces/ITrading.sol. The earlier Neg Risk address remains
# recalled, not verified here. Deployment and retirement dates remain UNKNOWN to this project: an archive-capable endpoint
# and the contract creation transactions are needed to establish them (BLOCKED without such an endpoint).
EXCHANGES = {
    "0xe111180000d2663c0091e4f400237545b87b996b": {"name": "CTF Exchange (current)", "status": "documented", "layout": "v2"},
    "0xe2222d279d744050d28e00520010520000310f59": {"name": "Neg Risk CTF Exchange (current)", "status": "documented", "layout": "v2_assumed"},
    "0xe3333700ca9d93003f00f0f71f8515005f6c00aa": {"name": "ExchangeV3 Poly v2 (PositionManager system)", "status": "documented", "layout": "unknown"},
    "0x4bfb41d5b3570defd03c39a9a4d8de6bd8b8982e": {"name": "CTF Exchange (earlier)", "status": "documented", "layout": "v1"},
    "0xc5d563a36ae78145c45a50134d48a1215220f80a": {"name": "Neg Risk CTF Exchange (earlier)", "status": "recalled_not_verified", "layout": "v1"},
}
ORDERS_MATCHED_V1_SIG = "OrdersMatched(bytes32,address,uint256,uint256,uint256,uint256)"   # documented v1 interface; live receipt not checked


def decode_order_filled_v1(log: dict) -> dict:
    """event OrderFilled(bytes32 indexed orderHash, address indexed maker, address indexed taker, uint256 makerAssetId,
    uint256 takerAssetId, uint256 makerAmountFilled, uint256 takerAmountFilled, uint256 fee). Asset id 0 is the collateral."""
    t, w = log["topics"], _words(log["data"])
    if len(t) != 4 or len(w) != 5:
        raise ValueError("unexpected OrderFilled v1 layout")
    return {"order_hash": t[1], "maker": topic_address(t[2]), "taker": topic_address(t[3]), "maker_asset_id": w[0], "taker_asset_id": w[1],
            "maker_amount": w[2], "taker_amount": w[3], "fee": w[4], "block_number": hex_to_int(log["blockNumber"]),
            "log_index": hex_to_int(log["logIndex"]), "tx_hash": log["transactionHash"], "address": log["address"].lower()}


def decode_orders_matched_v1(log: dict) -> dict:
    t, w = log["topics"], _words(log["data"])
    if len(t) != 3 or len(w) != 4:
        raise ValueError("unexpected OrdersMatched v1 layout")
    maker_asset, taker_asset = w[0], w[1]
    side = None if (maker_asset == 0) == (taker_asset == 0) else (0 if maker_asset == 0 else 1)
    token = None if side is None else (taker_asset if side == 0 else maker_asset)
    return {"taker_order_hash": t[1], "taker": topic_address(t[2]), "side": side, "token_id": token, "maker_amount": w[2], "taker_amount": w[3],
            "maker_asset_id": maker_asset, "taker_asset_id": taker_asset,
            "log_index": hex_to_int(log["logIndex"]), "tx_hash": log["transactionHash"]}
