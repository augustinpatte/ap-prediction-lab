"""Read-only Polygon JSON-RPC client (owner decision 2026-11-27, see CLAUDE.md).

JSON-RPC is carried by HTTP POST even for pure reads, so it cannot live in http.py (GET only). This module is
therefore deliberately tiny and hard-limited:

  * Only four read methods can be called. Anything else raises ForbiddenMethod BEFORE any network I/O.
  * Only the endpoint in the POLYGON_RPC_URL environment variable (or an explicit constructor argument) is used.
    https only, no user:password in the URL, no redirects. Free endpoints often put an access token in the URL
    path: that token is never logged or written to disk (see redact()).
  * No signing, no keys, no wallet, no eth_sendRawTransaction, no eth_call, no state change of any kind.
  * Pacing and a byte budget like http.py. 403, 429 and 451 are never routed around.

ASSUMPTION (unverified until a probe is run): the chosen endpoint serves eth_getLogs over block ranges of the
size requested. Providers differ; free tiers often cap the range. Range errors are surfaced, not worked around.
"""
from __future__ import annotations

import os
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


def redact(url: str) -> str:
    p = urlsplit(url)
    return f"{p.scheme}://{p.hostname}/<redacted>" if p.path not in ("", "/") else f"{p.scheme}://{p.hostname}"


def endpoint_from_env() -> str:
    url = os.environ.get("POLYGON_RPC_URL", "").strip()
    if not url:
        raise RpcNotConfigured("POLYGON_RPC_URL is not set. The blockchain channel is optional; see .env.example.")
    return url


class RpcClient:
    def __init__(self, url: str | None = None, requests_per_second: float = 5.0,
                 transport: httpx.BaseTransport | None = None, max_download_bytes: int = 200_000_000):
        url = url or endpoint_from_env()
        p = urlsplit(url)
        if p.scheme != "https":
            raise ValueError("RPC endpoint must be https")
        if p.username or p.password:
            raise ValueError("credentials in the RPC URL are forbidden")
        self._url = url
        self.label = redact(url)
        self._client = httpx.Client(transport=transport, timeout=httpx.Timeout(30.0, connect=10.0),
                                    follow_redirects=False, headers={"User-Agent": "appl-research/0.1 (read-only)"})
        self._min_interval = 1.0 / requests_per_second
        self._next = 0.0
        self._lock = threading.Lock()
        self._id = 0
        self.bytes_downloaded = 0
        self.requests_made = 0
        self.max_download_bytes = max_download_bytes

    def call(self, method: str, params: list | None = None):
        if method not in ALLOWED_METHODS:                 # refusal happens before any I/O
            raise ForbiddenMethod(f"{method} is not on the read-only allowlist {sorted(ALLOWED_METHODS)}")
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self._min_interval
            self._id += 1
            rid = self._id
        if slot > now:
            time.sleep(slot - now)
        body = {"jsonrpc": "2.0", "id": rid, "method": method, "params": params or []}
        r = self._client.post(self._url, json=body)
        with self._lock:
            self.requests_made += 1
            self.bytes_downloaded += len(r.content)
            over = self.bytes_downloaded > self.max_download_bytes
        if over:
            raise RuntimeError("RPC download budget exceeded")
        if r.status_code in (401, 403, 429, 451):
            raise RpcRefused(f"HTTP {r.status_code} from {self.label}. Not retried, not bypassed.")
        r.raise_for_status()
        doc = r.json()
        if "error" in doc:
            raise RuntimeError(f"RPC error from {self.label}: {doc['error']}")
        return doc["result"]

    def close(self) -> None:
        self._client.close()


# ---- decoding helpers (pure functions; no network) ---------------------------------------------------------

def hex_to_int(x: str) -> int:
    return int(x, 16)


def topic_address(topic: str) -> str:
    return "0x" + topic[-40:]


def decode_order_filled(log: dict) -> dict:
    """Decode a CTF-Exchange style OrderFilled log.
    event OrderFilled(bytes32 indexed orderHash, address indexed maker, address indexed taker,
                      uint256 makerAssetId, uint256 takerAssetId, uint256 makerAmountFilled,
                      uint256 takerAmountFilled, uint256 fee)
    ASSUMPTION: the V2 exchange (ExchangeV3) keeps this layout; the decoder is checked against real receipts in the
    reconciliation step and any mismatch is reported, never silently coerced."""
    t = log["topics"]
    data = log["data"][2:]
    words = [int(data[i:i + 64], 16) for i in range(0, len(data), 64)]
    if len(t) != 4 or len(words) < 5:
        raise ValueError("unexpected OrderFilled layout")
    return {"order_hash": t[1], "maker": topic_address(t[2]), "taker": topic_address(t[3]),
            "maker_asset_id": words[0], "taker_asset_id": words[1], "maker_amount": words[2],
            "taker_amount": words[3], "fee": words[4], "block_number": hex_to_int(log["blockNumber"]),
            "log_index": hex_to_int(log["logIndex"]), "tx_hash": log["transactionHash"], "address": log["address"].lower()}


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


ORDER_FILLED_SIG = "OrderFilled(bytes32,address,address,uint256,uint256,uint256,uint256,uint256)"
