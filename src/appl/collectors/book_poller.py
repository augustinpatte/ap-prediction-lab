"""Dataset D collector: read-only REST polling of public order books (owner decision 2026-11-27: no WebSocket).

Runs in the FOREGROUND, started by hand, bounded by --minutes and a byte budget. It is not a daemon and it
places nothing. One GET /book per token per cycle through ingestion/http.py (allowlisted, paced, budgeted).

What it preserves per record (the V3 timestamp requirements that exist on this channel):
  local_recv_ms     local wall clock when the response finished (time.time_ns, so wall clock, not monotonic)
  local_send_ms     local wall clock when the request started (bounds the true receipt time)
  srv_book_ts_ms    the exchange timestamp inside the book payload (milliseconds, verified in a live probe)
  book_hash         payload hash. An unchanged hash is stored as a compact "unchanged" row: freshness evidence
                    without duplicating the levels (deduplication)
  best 10 levels per side, depth within 1, 2 and 5 cents of the touch, tick size, min order size
  gap_s             seconds since the previous poll of the token; gaps above 3 x interval are flagged
CLOCK: the CLOB /time endpoint has 1 second resolution, so the offset between the local clock and the server is
known only to about +/- 0.5 s + rtt/2. It is measured at start and end of every run and stored.
ORDER ASSUMPTION CORRECTED BY A LIVE PROBE (2026-11-27): the documentation says bids descending and asks ascending.
The live service returned bids ASCENDING and asks DESCENDING (best price last). This module therefore never relies
on list order: best bid = max(bid prices), best ask = min(ask prices).
MIRROR ASSUMPTION: only the first outcome token is polled; the other token's ask ladder is taken as 1 - bid ladder
of the polled token. A small verification sample polls both tokens and reports the deviation.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import signal
import threading
import time
from pathlib import Path

from ..ingestion.http import AccessRefused, ReadOnlyClient
from ..ingestion.storage import DownloadLedger, write_json_atomic

CLOB = "https://clob.polymarket.com"
GAMMA = "https://gamma-api.polymarket.com"
BANDS = [(0.0, 0.15), (0.15, 0.35), (0.35, 0.55), (0.55, 0.75), (0.75, 0.90), (0.90, 0.985)]
PER_BAND = 12
LEVELS_KEPT = 10
KEYFRAME_EVERY = 20            # V3.1: a full book row at least every 20 polls of a token, so "unchanged" rows never chain indefinitely
CLOCK_EVERY_CYCLES = 20        # V3.1: clock offset measured during the run, not only at its two ends


def content_hash(bids, asks) -> str:
    """Our own hash of the normalized top levels. The exchange `hash` field alone is never trusted to prove 'unchanged': it may be
    absent (None == None would then suppress every later row), its algorithm is undocumented, and it may not cover the levels we
    store."""
    return hashlib.sha256(json.dumps([bids, asks]).encode()).hexdigest()[:20]


def read_segment(path: Path) -> tuple[list[dict], dict]:
    """Read a gzip jsonl segment (possibly several appended gzip members), tolerating an interrupted write: a killed process leaves
    a member without its trailer, and a last line without its newline. Everything decodable is kept. Returns (records, report);
    the report says that the tail was lost. Never raises on truncation."""
    import zlib
    rows, rep = [], {"truncated_tail": False, "bad_lines": 0}
    try:
        data = Path(path).read_bytes()
    except FileNotFoundError:
        return rows, rep
    text = b""
    while data:
        d = zlib.decompressobj(16 + zlib.MAX_WBITS)
        try:
            text += d.decompress(data)
        except zlib.error:
            rep["truncated_tail"] = True
            break
        if not d.eof:                                  # the member ended without its trailer: interrupted write
            rep["truncated_tail"] = True
            break
        data = d.unused_data                           # next appended member
    lines = text.decode("utf-8", errors="replace").split("\n")
    if lines and lines[-1] != "":
        rep["truncated_tail"] = True                   # partial last line: dropped and counted
        lines = lines[:-1]
    for ln in lines:
        if not ln.strip():
            continue
        try:
            rows.append(json.loads(ln))
        except ValueError:
            rep["bad_lines"] += 1
    return rows, rep


def rank(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def band_of(p: float) -> int | None:
    for i, (lo, hi) in enumerate(BANDS):
        if lo <= p < hi:
            return i
    return None


def parse_book(raw: dict) -> dict:
    """Normalize one /book payload. Never trusts list order. Sizes and prices are floats."""
    bids = sorted(((float(x["price"]), float(x["size"])) for x in raw.get("bids", [])), key=lambda t: -t[0])
    asks = sorted(((float(x["price"]), float(x["size"])) for x in raw.get("asks", [])), key=lambda t: t[0])
    bb, ba = (bids[0][0] if bids else None), (asks[0][0] if asks else None)

    def within(levels, touch, side, c):
        if touch is None:
            return 0.0
        return sum(s for p, s in levels if (touch - p <= c + 1e-9 if side == "bid" else p - touch <= c + 1e-9))
    return {"best_bid": bb, "best_ask": ba, "bids": bids[:LEVELS_KEPT], "asks": asks[:LEVELS_KEPT],
            "n_bid_levels": len(bids), "n_ask_levels": len(asks),
            "bid_depth_1c": within(bids, bb, "bid", 0.01), "ask_depth_1c": within(asks, ba, "ask", 0.01),
            "bid_depth_2c": within(bids, bb, "bid", 0.02), "ask_depth_2c": within(asks, ba, "ask", 0.02),
            "bid_depth_5c": within(bids, bb, "bid", 0.05), "ask_depth_5c": within(asks, ba, "ask", 0.05),
            "crossed": bool(bb is not None and ba is not None and bb >= ba),
            "srv_book_ts_ms": int(raw["timestamp"]) if raw.get("timestamp") else None, "book_hash": raw.get("hash"),
            "tick_size": raw.get("tick_size"), "min_order_size": raw.get("min_order_size"),
            "last_trade_price": raw.get("last_trade_price"), "neg_risk": raw.get("neg_risk")}


def select_tokens(client: ReadOnlyClient, seed: int, days: int = 30, per_band: int = PER_BAND) -> list[dict]:
    """Stratified draw of open markets by current price band. Selection sees price and end date only: never
    outcome, volume or profit. Pool = up to 100 markets per end-date day (Gamma default order), then sha256 rank."""
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    pool = {}
    for k in range(days):
        lo = (now + timedelta(days=k)).strftime("%Y-%m-%dT00:00:00Z")
        hi = (now + timedelta(days=k + 1)).strftime("%Y-%m-%dT00:00:00Z")
        rows = client.get_json(f"{GAMMA}/markets", {"closed": "false", "active": "true", "limit": 100,
                                                    "end_date_min": lo, "end_date_max": hi})
        for m in rows if isinstance(rows, list) else rows.get("markets", []):
            if not (m.get("enableOrderBook") and m.get("acceptingOrders")):
                continue
            try:
                toks = json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else m["clobTokenIds"]
                prices = [float(x) for x in (json.loads(m["outcomePrices"]) if isinstance(m["outcomePrices"], str) else m["outcomePrices"])]
            except (KeyError, ValueError, TypeError):
                continue
            if len(toks) != 2 or len(prices) != 2:
                continue
            b = band_of(prices[0])
            if b is None:
                continue
            pool[m["conditionId"]] = {"condition_id": m["conditionId"], "token": str(toks[0]), "token_other": str(toks[1]),
                                      "band": b, "price_at_selection": prices[0], "end_date": m.get("endDate"),
                                      "fee_type": m.get("feeType") or "none", "neg_risk": bool(m.get("negRisk")),
                                      "gamma_best_bid": m.get("bestBid"), "gamma_best_ask": m.get("bestAsk"),
                                      "gamma_spread": m.get("spread"), "tick": m.get("orderPriceMinTickSize")}
    out = []
    for b in range(len(BANDS)):
        cand = sorted((v for v in pool.values() if v["band"] == b), key=lambda v: rank(seed, v["condition_id"]))
        out += cand[:per_band]
    return out


class Collector:
    def __init__(self, client: ReadOnlyClient, outdir: Path, interval_s: float = 30.0, max_bytes: int = 150_000_000,
                 ledger_path: Path | None = None):
        self.client, self.out, self.interval = client, outdir, interval_s
        self.max_bytes = max_bytes
        self.ledger_path = ledger_path or outdir.parent / "download_ledger.json"   # outdir is data/prospective
        self.stop = False
        self.last: dict[str, dict] = {}
        self.stats = {"polls": 0, "errors": 0, "no_book_404": 0, "unchanged": 0, "gaps": 0, "refused": 0, "keyframes": 0,
                      "srv_ts_regressions": 0, "missing_exchange_hash": 0, "resumed_tokens": 0, "clock_checks": 0}
        self.seq = 0
        outdir.mkdir(parents=True, exist_ok=True)
        if threading.current_thread() is threading.main_thread():     # signal handlers can only be set from the main thread
            signal.signal(signal.SIGINT, self._sig)
            signal.signal(signal.SIGTERM, self._sig)

    def resume_from(self, seg: Path) -> dict:
        """Restore per-token state (last hash, last server timestamp, poll count) and the sequence counter from an existing segment,
        so a restart neither re-emits 'unchanged' rows against an unknown previous state nor loses the sequence. A token's first poll
        after the restart is always a full row and carries after_restart=True."""
        rows, rep = read_segment(seg)
        last = {}
        for r in rows:
            self.seq = max(self.seq, r.get("seq", 0))
            if r.get("kind") == "book":
                last[r["token"]] = r
        for tok, r in last.items():
            self.last[tok] = {"t": r["local_recv_ms"], "hash": None, "chash": None, "srv": r.get("srv_book_ts_ms"), "n": 0, "restored": True}
        self.stats["resumed_tokens"] = len(last)
        return {"records_read": len(rows), "tokens_restored": len(last), **rep}

    def _sig(self, *_):
        self.stop = True        # safe shutdown: finish the current request, flush, write the summary

    def clock(self) -> dict:
        t0 = time.time_ns() // 1_000_000
        srv = self.client.get_json(f"{CLOB}/time")
        t1 = time.time_ns() // 1_000_000
        srv_ms = int(srv) * 1000 if not isinstance(srv, dict) else int(srv.get("time", 0)) * 1000
        return {"local_send_ms": t0, "local_recv_ms": t1, "server_time_s": srv_ms // 1000, "rtt_ms": t1 - t0,
                "offset_ms_est": srv_ms + 500 - (t0 + t1) // 2, "resolution_ms": 1000}

    def record(self, tok: dict, raw: dict, t_send: int, t_recv: int, m_send_ns: int | None = None, m_recv_ns: int | None = None) -> dict:
        b = parse_book(raw)
        ch = content_hash(b["bids"], b["asks"])
        prev = self.last.get(tok["token"])
        gap = None if prev is None else (t_recv - prev["t"]) / 1000.0
        self.seq += 1
        rec = {"kind": "book", "seq": self.seq, "token": tok["token"], "market": tok["condition_id"], "band": tok["band"],
               "fee_type": tok["fee_type"], "end_date": tok["end_date"], "local_send_ms": t_send, "local_recv_ms": t_recv,
               "local_send_mono_ns": m_send_ns, "local_recv_mono_ns": m_recv_ns,
               "srv_book_ts_ms": b["srv_book_ts_ms"], "book_hash": b["book_hash"], "content_hash": ch, "gap_s": gap,
               "gap_flag": bool(gap is not None and gap > 3 * self.interval)}
        if gap and rec["gap_flag"]:
            self.stats["gaps"] += 1
        if b["book_hash"] is None:
            self.stats["missing_exchange_hash"] += 1
        n = 0 if prev is None else prev["n"] + 1
        if prev is not None and prev.get("restored"):
            rec["after_restart"] = True
        if prev is not None and prev.get("srv") and b["srv_book_ts_ms"] and b["srv_book_ts_ms"] < prev["srv"]:
            rec["srv_ts_regressed"] = True            # an older exchange timestamp after a newer one: out-of-order or cached response
            self.stats["srv_ts_regressions"] += 1
        # UNCHANGED requires ALL of: a previous state in THIS run (not restored), our own content hash equal, the exchange hash equal AND
        # present, and a keyframe not due. Anything else stores the full book (a missing or equal-by-accident hash can never hide a change).
        same = (prev is not None and not prev.get("restored") and prev.get("chash") == ch and b["book_hash"] is not None
                and prev.get("hash") == b["book_hash"])
        keyframe_due = n % KEYFRAME_EVERY == 0
        if same and not keyframe_due:
            rec["unchanged"] = True
            self.stats["unchanged"] += 1
        else:
            if same and keyframe_due:
                self.stats["keyframes"] += 1
                rec["keyframe"] = True
            rec.update({k: v for k, v in b.items() if k not in ("srv_book_ts_ms", "book_hash")})
        self.last[tok["token"]] = {"t": t_recv, "hash": b["book_hash"], "chash": ch, "srv": b["srv_book_ts_ms"] or (prev or {}).get("srv"), "n": n}
        return rec

    def run(self, tokens: list[dict], minutes: float, label: str, progress=print) -> dict:
        t_end = time.monotonic() + minutes * 60
        seg = self.out / f"books_{label}.jsonl.gz"
        start_bytes = self.client.bytes_downloaded
        resumed = self.resume_from(seg) if seg.exists() else None
        clk0 = self.clock()
        cycles, consecutive = 0, 0
        with gzip.open(seg, "at") as f:
            f.write(json.dumps({"kind": "run_start", "label": label, "clock": clk0, "n_tokens": len(tokens), "resumed": resumed,
                                "interval_s": self.interval, "bands": BANDS, "seq": self.seq + 1}) + "\n")
            self.seq += 1
            while not self.stop and time.monotonic() < t_end:
                c0 = time.monotonic()
                for tok in tokens:
                    if self.stop or time.monotonic() >= t_end:
                        break
                    if self.client.bytes_downloaded - start_bytes > self.max_bytes:
                        self.stop = True
                        progress("byte budget reached: stopping")
                        break
                    ts = time.time_ns() // 1_000_000
                    ms = time.monotonic_ns()
                    try:
                        raw = self.client.get_json(f"{CLOB}/book", {"token_id": tok["token"]})
                    except AccessRefused as e:
                        self.stats["refused"] += 1
                        f.write(json.dumps({"kind": "refused", "ts": ts, "why": str(e)[:120]}) + "\n")
                        self.stop = True       # never route around a refusal
                        break
                    except Exception as e:     # noqa: BLE001 - network or HTTP error: counted, then continue
                        msg = str(e)
                        self.stats["errors"] += 1
                        self.stats["no_book_404"] += "404" in msg
                        consecutive += 1
                        f.write(json.dumps({"kind": "error", "token": tok["token"], "ts": ts, "why": msg[:120]}) + "\n")
                        if consecutive >= 25:
                            self.stop = True
                            progress("25 consecutive errors: stopping")
                        continue
                    consecutive = 0
                    tr = time.time_ns() // 1_000_000
                    mr = time.monotonic_ns()
                    f.write(json.dumps(self.record(tok, raw, ts, tr, ms, mr)) + "\n")
                    self.stats["polls"] += 1
                cycles += 1
                if cycles % CLOCK_EVERY_CYCLES == 0 and not self.stop:
                    try:
                        f.write(json.dumps({"kind": "clock", "cycle": cycles, "clock": self.clock()}) + "\n")
                        self.stats["clock_checks"] += 1
                    except Exception:                                  # noqa: BLE001 - a failed clock check never stops collection
                        pass
                f.write(json.dumps({"kind": "heartbeat", "ts": time.time_ns() // 1_000_000, "cycle": cycles,
                                    "stats": dict(self.stats), "bytes": self.client.bytes_downloaded - start_bytes}) + "\n")
                f.flush()
                write_json_atomic(self.out / f"checkpoint_{label}.json", {"cycle": cycles, "stats": self.stats,
                                                                          "tokens": [t["token"] for t in tokens]})
                progress(f"cycle {cycles}: polls={self.stats['polls']} errors={self.stats['errors']} "
                         f"MB={(self.client.bytes_downloaded - start_bytes) / 1e6:.1f}")
                rest = self.interval - (time.monotonic() - c0)
                while rest > 0 and not self.stop and time.monotonic() < t_end:
                    time.sleep(min(rest, 1.0))
                    rest -= 1.0
            clk1 = self.clock()
            f.write(json.dumps({"kind": "run_end", "clock": clk1, "cycles": cycles, "stats": self.stats}) + "\n")
        total = self.client.bytes_downloaded - start_bytes
        DownloadLedger(self.ledger_path).add(f"D collector {label}", total,
                                                                         f"requests={self.client.requests_made}")
        return {"segment": str(seg), "cycles": cycles, "stats": self.stats, "bytes": total, "clock_start": clk0, "clock_end": clk1}
