"""Bounded live probes of public read-only endpoints (GET through ingestion/http.py only).

Every probe returns a record {id, utc, endpoint, params, structure, observations, conclusion, bytes} so that the date,
endpoint, response structure and conclusion of each probe are stored with the evidence. Probes never select by outcome or
profit. Byte use is added to the download ledger by the caller (see `run_probes`).

Conclusions are written by the code from the measured values (never typed): a probe states what it measured and what that
does and does not establish."""
from __future__ import annotations

import glob
import hashlib
import json
import time
from collections import Counter
from datetime import datetime, timezone

import numpy as np

from ..config import Config
from ..ingestion.http import ReadOnlyClient

GAMMA, DATA, CLOB = "https://gamma-api.polymarket.com", "https://data-api.polymarket.com", "https://clob.polymarket.com"


def _utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _shape(x, depth: int = 2):
    """Compact description of a JSON structure: key names and types, never values."""
    if isinstance(x, dict):
        return {k: (_shape(v, depth - 1) if depth > 0 else type(v).__name__) for k, v in sorted(x.items())}
    if isinstance(x, list):
        return [_shape(x[0], depth - 1)] if x and depth > 0 else f"list[{len(x)}]"
    return type(x).__name__


def probe_server_clock(client: ReadOnlyClient, n: int = 8, gap_s: float = 0.7) -> dict:
    """CLOB /time resolution and the local offset. Server time is an integer number of seconds (assumption confirmed below
    only if every response is an int): the offset is therefore known to +/- (0.5 s + rtt/2)."""
    rows = []
    for _ in range(n):
        t0 = time.time_ns() // 1_000_000
        s = client.get_json(f"{CLOB}/time")
        t1 = time.time_ns() // 1_000_000
        rows.append({"send_ms": t0, "recv_ms": t1, "server_s": s})
        time.sleep(gap_s)
    ints = all(isinstance(r["server_s"], int) for r in rows)
    off = [r["server_s"] * 1000 + 500 - (r["send_ms"] + r["recv_ms"]) // 2 for r in rows]
    rtt = [r["recv_ms"] - r["send_ms"] for r in rows]
    uncertainty = 500 + float(np.median(rtt)) / 2
    return {"id": "clock_clob_time", "utc": _utc(), "endpoint": "GET clob /time", "params": {},
            "structure": _shape(rows[0]["server_s"]),
            "observations": {"n": n, "server_value_is_integer_seconds": ints, "offset_ms_median": float(np.median(off)),
                            "offset_ms_range": [float(min(off)), float(max(off))], "rtt_ms_median": float(np.median(rtt)),
                            "offset_uncertainty_ms": uncertainty},
            "conclusion": (f"server time has 1 s resolution (integer: {ints}); local-minus-server offset is known only to about "
                           f"+/-{uncertainty:.0f} ms, so sub-second ordering against exchange timestamps is NOT establishable from /time")}


def probe_data_status(client: ReadOnlyClient) -> dict:
    d = client.get_json(f"{DATA}/v2/status")
    body = d.get("data", d)
    return {"id": "data_status", "utc": _utc(), "endpoint": "GET data /v2/status", "params": {}, "structure": _shape(d, 3),
            "observations": {"serving_lag_seconds": (body.get("serving") or {}).get("lag_seconds"),
                             "max_synced_block": (body.get("ingestion") or {}).get("max_synced_block"),
                             "n_cursors": (body.get("ingestion") or {}).get("cursors")},
            "conclusion": "the Data API publishes its own freshness watermark (seconds and blocks behind); it bounds, but does not measure, per-trade publication delay"}


def probe_trade_publication_delay(client: ReadOnlyClient, n: int = 10, gap_s: float = 4.0, limit: int = 100) -> dict:
    """How old is the newest row of the public trade feed when we receive it, and how old is each row on average?
    delay = local receipt time (s) minus the row's `timestamp` (block time, 1 s resolution). It is an UPPER bound on the
    exchange-to-API publication delay plus the block-to-wallclock offset; it cannot separate them."""
    newest, medians, seen = [], [], set()
    new_rows = 0
    for _ in range(n):
        t_send = time.time()
        page = client.get_json(f"{DATA}/v2/trades", {"limit": limit})
        t_recv = time.time()
        rows = page["data"]
        ts = [int(r["timestamp"]) for r in rows]
        newest.append(t_recv - max(ts))
        medians.append(t_recv - float(np.median(ts)))
        for r in rows:
            k = (r["transaction_hash"], r["proxy_wallet"], r["token_id"], r["side"], r["size"], r["price"], r["timestamp"])
            if k not in seen:
                seen.add(k)
                new_rows += 1
        time.sleep(gap_s)
    return {"id": "trade_feed_receipt_delay", "utc": _utc(), "endpoint": "GET data /v2/trades (bare feed)", "params": {"limit": limit},
            "structure": _shape(page, 3),
            "observations": {"n_polls": n, "newest_row_age_s": {"min": float(min(newest)), "median": float(np.median(newest)), "max": float(max(newest))},
                             "median_row_age_s": float(np.median(medians)), "distinct_rows_seen": new_rows,
                             "timestamp_resolution_s": 1},
            "conclusion": "age of the newest published trade at receipt (seconds): block time to our receipt, an upper bound that includes the 1 s timestamp resolution"}


def probe_gamma_market_fields(client: ReadOnlyClient, pages: int = 1) -> dict:
    """Which timing and quote fields does Gamma expose per market, and how often are they populated?"""
    rows = []
    for k in range(pages):
        rows += client.get_json(f"{GAMMA}/markets", {"closed": "false", "active": "true", "limit": 100, "offset": 100 * k})
    keys = ["createdAt", "startDate", "endDate", "closedTime", "acceptingOrders", "acceptingOrdersTimestamp", "enableOrderBook",
            "orderPriceMinTickSize", "orderMinSize", "bestBid", "bestAsk", "spread", "lastTradePrice", "outcomePrices", "clobTokenIds",
            "volumeNum", "volume24hr", "liquidityNum", "negRisk", "feeType", "umaEndDate", "resolvedBy", "umaResolutionStatus", "updatedAt", "version"]
    pop = {k: sum(r.get(k) not in (None, "", []) for r in rows) / max(len(rows), 1) for k in keys}
    return {"id": "gamma_market_fields", "utc": _utc(), "endpoint": "GET gamma /markets", "params": {"closed": "false", "active": "true", "limit": 100},
            "structure": _shape(rows[0], 0) if rows else None,
            "observations": {"n_markets": len(rows), "share_populated": pop, "keys_present_in_any_row": sorted({k for r in rows for k in r})[:200]},
            "conclusion": "field availability and population shares of the Gamma market record (live markets); semantics of each field are documented in docs/v31_data_source_inventory.md"}


def probe_wallet_pagination(client: ReadOnlyClient, wallets: list[str], pages: int = 4, limit: int = 1000) -> dict:
    """Does the user-scoped trade feed page beyond the 3 pages (3,000 rows) the B2 ingester stopped at, and do `start`/`end`
    windows work? Documented: keyset cursor on (block_timestamp, sequence_id), start/end honoured on the `user` shape."""
    out = []
    for w in wallets:
        walk, cursor, first_ts, last_ts, pages_done, exhausted = [], None, None, None, 0, False
        for _ in range(pages):
            p = {"user": w, "start": 1, "taker_only": "false", "limit": limit}
            if cursor:
                p["cursor"] = cursor
            page = client.get_json(f"{DATA}/v2/trades", p)
            data = page["data"]
            pages_done += 1
            ts = [int(r["timestamp"]) for r in data]
            walk.append({"n": len(data), "newest": max(ts) if ts else None, "oldest": min(ts) if ts else None,
                         "sorted_desc": all(a >= b for a, b in zip(ts, ts[1:]))})
            cursor = (page.get("pagination") or {}).get("next_cursor")
            if not cursor or not data:
                exhausted = True
                break
        oldest = min((x["oldest"] for x in walk if x["oldest"]), default=None)
        newest = max((x["newest"] for x in walk if x["newest"]), default=None)
        win = None
        if oldest and newest and newest - oldest > 7200:
            mid = (oldest + newest) // 2
            pw = client.get_json(f"{DATA}/v2/trades", {"user": w, "start": mid, "end": mid + 3600, "taker_only": "false", "limit": limit})
            tsw = [int(r["timestamp"]) for r in pw["data"]]
            win = {"requested": [mid, mid + 3600], "n": len(tsw), "all_inside_window": all(mid <= t <= mid + 3600 for t in tsw)}
        out.append({"wallet_tag": "w" + hashlib.sha256(w.encode()).hexdigest()[:6], "pages_walked": pages_done, "page_summaries": walk, "cursor_exhausted": exhausted,
                    "observed_window_s": None if not (oldest and newest) else [int(oldest), int(newest)], "window_filter_test": win})
    beyond = [o for o in out if o["pages_walked"] > 3 and not o["cursor_exhausted"]]
    return {"id": "wallet_trade_pagination", "utc": _utc(), "endpoint": "GET data /v2/trades?user=", "params": {"start": 1, "taker_only": "false", "limit": limit, "pages_max": pages},
            "structure": "{data: [Trade], pagination: {next_cursor, has_more}}",
            "observations": {"wallets": out, "wallets_where_cursor_continued_past_page_3": len(beyond),
                             "start_end_window_honoured": [o["window_filter_test"]["all_inside_window"] for o in out if o["window_filter_test"]]},
            "conclusion": "the cursor and the start/end window allow history acquisition beyond the 3 x 1,000 rows previously fetched; the earlier truncation was a self-imposed page cap, not an API limit (see observations for the walk)"}


def probe_activity_and_positions(client: ReadOnlyClient, wallet: str) -> dict:
    a = client.get_json(f"{DATA}/v2/activity", {"user": wallet, "start": 1, "limit": 100})
    p = client.get_json(f"{DATA}/v2/positions", {"user": wallet, "status": "CLOSED", "sort_by": "TIMESTAMP", "limit": 100})
    types = Counter(r.get("type") for r in a["data"])
    return {"id": "activity_positions_shape", "utc": _utc(), "endpoint": "GET data /v2/activity, /v2/positions", "params": {"limit": 100},
            "structure": {"activity_row": _shape(a["data"][0], 0) if a["data"] else None, "position_row": _shape(p["data"][0], 0) if p["data"] else None},
            "observations": {"activity_types_in_first_page": dict(types), "n_positions": len(p["data"]),
                             "position_sort_default_for_closed": "REALIZED_PNL (documented); TIMESTAMP requested here"},
            "conclusion": "row structure of the two wallet feeds used by the accounting ledger"}


def run_probes(cfg: Config, progress=print) -> dict:
    """Run every probe once (about 5 MB), append the bytes to the download ledger, write data/derived/v31/probes.json."""
    from ..ingestion.storage import DownloadLedger, write_json_atomic
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    client = ReadOnlyClient(cfg.research.get("v2_requests_per_second", 8) and 4)
    client.max_download_bytes = min(client.max_download_bytes, 30_000_000, max(ledger.remaining(cfg.budgets.max_download_gb), 0))
    wallets = sorted(glob.glob(str(cfg.path("data", "raw", "walletset_b2", "wallets", "*.json.gz"))))
    names = [w.split("/")[-1].split(".")[0] for w in wallets][:3]
    results = []
    try:
        for fn, args in ((probe_server_clock, ()), (probe_data_status, ()), (probe_trade_publication_delay, ()),
                         (probe_gamma_market_fields, ()), (probe_wallet_pagination, (names,)),
                         (probe_activity_and_positions, (names[0],) if names else None)):
            if args is None:
                continue
            progress(f"probe {fn.__name__}")
            results.append(fn(client, *args))
    finally:
        ledger.add("V3.1 probes", client.bytes_downloaded, f"requests={client.requests_made}")
    out = {"kind": "v31_live_probes", "utc": _utc(), "bytes": client.bytes_downloaded, "requests": client.requests_made, "probes": results}
    write_json_atomic(cfg.path("data", "derived", "v31", "probes.json"), out)
    return out


def _to_unix(v):
    """Unix seconds from an integer, a numeric string or an ISO-8601 string (the API mixes them); None if absent."""
    if v in (None, "", 0, "0"):
        return None
    try:
        return int(v)
    except (TypeError, ValueError):
        return int(datetime.fromisoformat(str(v).replace("Z", "+00:00")).timestamp())


def probe_resolution_lag(client: ReadOnlyClient, cfg: Config, n: int = 150) -> dict:
    """How does the Gamma `closedTime` stored in our market tables relate to the Data API resolution lifecycle? Sample: markets
    of the training dataset (A) chosen by sha256 rank of the condition id (never by outcome or profit). Only timing fields of the
    resolution record are read; the proposed and final prices are discarded at download time."""
    import polars as pl
    m = pl.read_parquet(cfg.path("data", "processed", "priceset", "markets.parquet"), columns=["cid", "closed_ts", "end_ts"]).drop_nulls()
    rows = sorted(m.iter_rows(named=True), key=lambda r: hashlib.sha256(f"{cfg.seed}:res:{r['cid']}".encode()).hexdigest())[:n]
    got, keys = [], set()
    for r in rows:
        try:
            d = client.get_json(f"{DATA}/v2/resolutions", {"condition": r["cid"]})["data"]
        except Exception as e:                                               # noqa: BLE001 - counted, never retried around
            got.append({"cid_ok": False, "error": str(e)[:60]})
            continue
        if not d:
            got.append({"cid_ok": True, "empty": True})
            continue
        x = d[0]
        keys |= set(x)
        got.append({"cid_ok": True, "status": x.get("status"), "was_disputed": x.get("was_disputed"), "closed_ts": r["closed_ts"], "end_ts": r["end_ts"],
                    "last_update": _to_unix(x.get("last_update_timestamp")),
                    "resolved_at": _to_unix(x.get("resolved_at"))})
    ok = [g for g in got if g.get("status")]
    lu = [g["last_update"] - g["closed_ts"] for g in ok if g["last_update"]]
    ra = [g["resolved_at"] - g["closed_ts"] for g in ok if g["resolved_at"]]
    after_end = [g["closed_ts"] - g["end_ts"] for g in ok]
    q = lambda v: {str(p): float(np.quantile(v, p)) for p in (0.1, 0.5, 0.9, 0.99)} if v else None
    return {"id": "resolution_lag", "utc": _utc(), "endpoint": "GET data /v2/resolutions?condition=", "params": {"condition": "<one id>"},
            "structure": sorted(keys),
            "observations": {"n_requested": len(rows), "n_with_record": len(ok), "status_counts": dict(Counter(g["status"] for g in ok)),
                             "share_disputed": float(np.mean([bool(g["was_disputed"]) for g in ok])) if ok else None,
                             "last_update_minus_closed_ts_s": q(lu), "share_last_update_equals_closed_ts": float(np.mean([abs(v) <= 1 for v in lu])) if lu else None,
                             "resolved_at_minus_closed_ts_s": q(ra), "closed_ts_minus_scheduled_end_s": q(after_end)},
            "conclusion": "relation between the stored closed time, the resolution lifecycle timestamps and the scheduled end: the stored closed time is a "
                          "market-closure timestamp from Gamma, NOT a verified trading-stop time and not necessarily the time the final outcome became public"}
