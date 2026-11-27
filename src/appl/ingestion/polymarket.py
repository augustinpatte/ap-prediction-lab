"""Official public Polymarket APIs (read-only, unauthenticated).

STATUS: executed against the live service on 2026-11-27 (see docs/api_verification.md).
Verified live on that date:
  * /markets/keyset returns {"markets": [...], "next_cursor": "..."}; the page size is capped at 100;
    closed=true, end_date_min and end_date_max are honoured (still re-checked row by row below).
  * /v2/trades honours condition=<id>, limit (<= 1000) and taker_only, and pages by pagination.next_cursor
    (60 consecutive pages worked); rows come newest first.
  * outcome_index is 999 and outcome is empty in the unfiltered global feed. For a condition-filtered
    feed it was correct in the sample checked, but it is NEVER trusted: outcome mapping goes through
    token_id and the market's own clobTokenIds (see normalization).
Still assumptions (not verifiable from the outside):
  * taker_only=true returns each fill exactly once (taker side). Maker-side wallets are therefore absent.
  * Gamma lists every closed market in the window. Listing completeness is checked by counts, not proven.
Market selection is a hash sample of every closed market in a date window. It never filters on
outcome, final volume or later performance.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
from collections import Counter
from pathlib import Path

from ..config import Config
from .http import ReadOnlyClient
from .progress import ProgressMeter
from .storage import BudgetExceeded, Checkpoint, DownloadLedger, check_budget, dir_size_bytes, write_json_atomic

GAMMA = "https://gamma-api.polymarket.com"
DATA = "https://data-api.polymarket.com"
GAMMA_PAGE = 100          # the live API caps /markets/keyset pages at 100 rows
TRADES_PAGE = 1000
SAVE_EVERY_PAGES = 20


class RuntimeBudgetExceeded(RuntimeError):
    pass


def _rank(seed: int, cid: str) -> str:
    return hashlib.sha256(f"{seed}:{cid}".encode()).hexdigest()


def hash_sample(markets: list[dict], n: int, seed: int) -> list[dict]:
    unique = {m["conditionId"]: m for m in markets if m.get("conditionId")}
    ranked = sorted(unique, key=lambda c: _rank(seed, c))
    return [unique[c] for c in ranked[:n]]


# Only what normalization reads. Descriptions, images and the full event payload are dropped
# (about 6 KB per market on the wire). Volume is deliberately NOT kept: selection never sees it.
SLIM_KEYS = ("conditionId", "question", "outcomes", "outcomePrices", "clobTokenIds", "closed", "closedTime",
             "umaEndDate", "umaResolutionStatus", "startDate", "createdAt", "endDate", "negRisk", "category")


def slim_market(m: dict) -> dict:
    out = {k: m[k] for k in SLIM_KEYS if k in m}
    ev = (m.get("events") or [None])[0]
    if ev:
        out["events"] = [{k: ev[k] for k in ("id", "slug", "title", "seriesSlug") if k in ev}]
    if m.get("tags"):
        out["tags"] = [{k: t[k] for k in ("slug", "label") if k in t} for t in m["tags"]]
    return out


def _listing_page(client: ReadOnlyClient, end_min: str, end_max: str, cursor: str | None):
    params = {"closed": "true", "limit": GAMMA_PAGE, "include_tag": "true",
              "end_date_min": end_min, "end_date_max": end_max}
    if cursor:
        params["after_cursor"] = cursor
    page = client.get_json(f"{GAMMA}/markets/keyset", params)
    items = page.get("markets", page.get("data"))
    if items is None:
        raise ValueError(f"unexpected Gamma response keys: {sorted(page)}. The schema has changed.")
    return items, page.get("next_cursor")


def list_closed_markets(client: ReadOnlyClient, end_min: str, end_max: str, max_pages: int = 2000) -> list[dict]:
    """Whole listing in memory. Fine for small windows and tests; ingest() streams instead."""
    markets, cursor, seen = [], None, set()
    for _ in range(max_pages):
        items, cursor = _listing_page(client, end_min, end_max, cursor)
        markets.extend(items)
        if not cursor:
            return markets
        if cursor in seen:
            raise RuntimeError("listing cursor repeated")
        seen.add(cursor)
    raise RuntimeError("listing exceeded max_pages: narrow the date window (a partial list would bias the sample)")


def fetch_trades(client: ReadOnlyClient, condition_id: str, max_trades: int, stats: dict | None = None,
                 on_page=None) -> tuple[list[dict], bool]:
    """Return (trades, truncated). taker_only=true so each fill appears once, on the taker side.

    Rows whose condition_id differs from the one requested are dropped and counted: the server-side
    filter is verified, not assumed. Newest rows come first, so truncation removes the OLDEST trades."""
    stats = stats if stats is not None else {}
    stats.update(pages=0, condition_mismatch=0, empty_page_with_cursor=0)
    rows, cursor, seen_cursors = [], None, set()
    while True:
        params = {"condition": condition_id, "limit": TRADES_PAGE, "taker_only": "true"}
        if cursor:
            params["cursor"] = cursor
        page = client.get_json(f"{DATA}/v2/trades", params)
        stats["pages"] += 1
        data = page["data"]
        good = [t for t in data if str(t.get("condition_id", "")).lower() == condition_id.lower()]
        stats["condition_mismatch"] += len(data) - len(good)
        rows.extend(good)
        pg = page.get("pagination") or {}
        cursor = pg.get("next_cursor")
        if on_page:
            on_page(len(rows))
        if not cursor or pg.get("has_more") is False:
            return rows, False
        if not data:
            stats["empty_page_with_cursor"] += 1
            return rows, False
        if cursor in seen_cursors:
            raise RuntimeError("pagination cursor repeated")
        seen_cursors.add(cursor)
        if len(rows) >= max_trades:
            return rows, True


def _in_window(m: dict, end_min: str, end_max: str) -> bool | None:
    from ..normalization.polymarket import parse_time_ms
    e = parse_time_ms(m.get("endDate"))
    if e is None:
        return None
    return parse_time_ms(end_min) <= e <= parse_time_ms(end_max)


def _survey_add(sv: dict, m: dict, in_window: bool | None) -> None:
    from ..normalization.polymarket import category, parse_time_ms
    sv["rows"] += 1
    sv["out_of_window"] += in_window is False
    sv["no_end_date"] += in_window is None
    sv["by_end_month"][str(m.get("endDate") or "")[:7] or "none"] += 1
    s, e = parse_time_ms(m.get("startDate") or m.get("createdAt")), parse_time_ms(m.get("endDate"))
    if s is None or e is None:
        bucket = "unknown"
    else:
        h = (e - s) / 3.6e6
        bucket = "<=1h" if h <= 1 else "<=24h" if h <= 24 else "<=7d" if h <= 168 else ">7d"
    sv["by_duration"][bucket] += 1
    sv["by_category"][category(m)] += 1
    try:
        n_out = len(json.loads(m["outcomes"]) if isinstance(m.get("outcomes"), str) else m.get("outcomes") or [])
    except (ValueError, TypeError):
        n_out = -1
    sv["by_n_outcomes"][str(n_out)] += 1
    sv["by_uma_status"][str(m.get("umaResolutionStatus") or "none")] += 1


def _new_survey() -> dict:
    return {"rows": 0, "out_of_window": 0, "no_end_date": 0, "missing_condition_id": 0,
            "duplicate_rows_this_session": 0, "by_end_month": Counter(), "by_duration": Counter(),
            "by_category": Counter(), "by_n_outcomes": Counter(), "by_uma_status": Counter()}


def _survey_dump(sv: dict) -> dict:
    return {k: (dict(sorted(v.items())) if isinstance(v, Counter) else v) for k, v in sv.items()}


def _survey_load(d: dict) -> dict:
    return {k: (Counter(v) if isinstance(v, dict) else v) for k, v in d.items()}


def build_sample(client: ReadOnlyClient, raw: Path, sel: dict, seed: int, meter: ProgressMeter,
                 deadline: float, max_pages: int, clock=time.monotonic) -> tuple[list[dict], dict]:
    """Stream the whole listing, keep only the top-N by hash, and save a resumable state every few pages."""
    state_file = raw / "listing_state.json"
    params = {"end_min": sel["end_date_min"], "end_max": sel["end_date_max"],
              "max_markets": sel["max_markets"], "seed": seed}
    state = {"params": params, "cursor": None, "pages": 0, "sample": {}, "survey": _survey_dump(_new_survey())}
    if state_file.exists():
        state = json.loads(state_file.read_text())
        if state["params"] != params:
            raise RuntimeError(f"{state_file} was made with different parameters {state['params']}. "
                               "Delete it deliberately if you want a fresh listing.")
        meter.say(f"  resuming listing at page {state['pages']} ({len(state['sample'])} sampled so far)")
    sv = _survey_load(state["survey"])
    sample: dict[str, dict] = state["sample"]          # cid -> {"rank": ..., "market": slim}
    if state.get("complete"):   # crashed after the last page but before markets.json was written
        return [sample[c]["market"] for c in sorted(sample, key=lambda c: sample[c]["rank"])], sv
    cursor, pages, seen_cursors, empty_in_a_row = state["cursor"], state["pages"], set(), 0

    def save():
        state.update(cursor=cursor, pages=pages, sample=sample, survey=_survey_dump(sv))
        write_json_atomic(state_file, state)

    while True:
        if clock() > deadline:
            save()
            raise RuntimeBudgetExceeded("runtime budget reached during listing. Progress is saved: run the same "
                                        "command again to resume.")
        if pages >= max_pages:
            save()
            raise RuntimeError(f"listing exceeded {max_pages} pages ({sv['rows']} markets scanned). A partial "
                               "list would bias the sample: narrow the window or raise max_listing_pages.")
        items, cursor = _listing_page(client, sel["end_date_min"], sel["end_date_max"], cursor)
        pages += 1
        empty_in_a_row = empty_in_a_row + 1 if not items else 0
        if empty_in_a_row >= 3:
            raise RuntimeError("three empty listing pages in a row with a continuation cursor")
        for m in items:
            cid = m.get("conditionId")
            if not cid:
                sv["missing_condition_id"] += 1
                continue
            in_window = _in_window(m, sel["end_date_min"], sel["end_date_max"])
            _survey_add(sv, m, in_window)
            if in_window is False:
                continue  # window is a selection rule; never let a server quirk widen it
            if cid in sample:
                sv["duplicate_rows_this_session"] += 1
                continue
            sample[cid] = {"rank": _rank(seed, cid), "market": slim_market(m)}
        if len(sample) > sel["max_markets"]:
            keep = sorted(sample, key=lambda c: sample[c]["rank"])[:sel["max_markets"]]
            sample = {c: sample[c] for c in keep}
        meter.tick(f"listing: page {pages}, {sv['rows']} markets scanned, {len(sample)} sampled")
        if cursor and cursor in seen_cursors:
            raise RuntimeError("listing cursor repeated")
        if cursor:
            seen_cursors.add(cursor)
        if pages % SAVE_EVERY_PAGES == 0:
            save()
        if not cursor:
            state["complete"] = True
            save()
            meter.tick(f"listing complete: {pages} pages, {sv['rows']} markets scanned, {len(sample)} sampled",
                       force=True)
            return [sample[c]["market"] for c in sorted(sample, key=lambda c: sample[c]["rank"])], sv


def ingest(cfg: Config, profile: str, client: ReadOnlyClient | None = None, progress=print,
           clock=time.monotonic, meter_every_s: float = 5.0) -> Path:
    spec = cfg.sources["polymarket_public"]
    sel = spec[profile]
    name = "polymarket" if profile == "research" else "polymarket_smoke"
    raw = cfg.path("data", "raw", name)
    (raw / "trades").mkdir(parents=True, exist_ok=True)
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    left = ledger.remaining(cfg.budgets.max_download_gb)
    if left <= 0:
        raise BudgetExceeded(f"the {cfg.budgets.max_download_gb} GB download budget is used up "
                             f"({ledger.total() / 1e9:.2f} GB in {cfg.path('data', 'download_ledger.json')})")
    client = client or ReadOnlyClient(spec["requests_per_second"])
    start_bytes = client.bytes_downloaded
    # whatever client is used, this run may only transfer what the project-wide budget still allows
    client.max_download_bytes = min(client.max_download_bytes, start_bytes + left)
    try:
        return _ingest(cfg, profile, spec, sel, name, raw, client, progress, clock, meter_every_s)
    finally:   # recorded even when interrupted, refused or stopped by a budget
        ledger.add(f"ingest {name}", client.bytes_downloaded - start_bytes)


def _ingest(cfg, profile, spec, sel, name, raw, client, progress, clock, meter_every_s) -> Path:
    budget_gb = cfg.budgets.max_storage_gb
    meter = ProgressMeter(progress, client, cfg.path("data"), budget_gb, every_s=meter_every_s, clock=clock)
    deadline = clock() + cfg.budgets.max_runtime_minutes * 60
    progress(f"ingest {name}: window {sel['end_date_min']} .. {sel['end_date_max']}, "
             f"up to {sel['max_markets']} markets, up to {sel['max_trades_per_market']} taker trades each")

    sample_file = raw / "markets.json"
    if sample_file.exists():
        sample = json.loads(sample_file.read_text())
        progress(f"  listing already done: {len(sample)} markets in {sample_file}")
    else:
        sample, survey = build_sample(client, raw, sel, cfg.seed, meter, deadline,
                                      int(spec.get("max_listing_pages", 5000)), clock)
        write_json_atomic(sample_file, sample)
        write_json_atomic(raw / "listing_survey.json", _survey_dump(survey))
        progress(f"  listed {survey['rows']} closed markets in the window, sampled {len(sample)}; "
                 f"survey in {raw / 'listing_survey.json'}")

    ck = Checkpoint(raw / "checkpoint.json")
    total = len(sample)
    done_before = sum(ck.done(m["conditionId"]) for m in sample)
    if done_before:
        progress(f"  resuming trades: {done_before}/{total} markets already downloaded")
    gz_bytes = [v.get("gz_bytes", 0) for v in ck.data.values() if isinstance(v, dict)]
    for i, m in enumerate(sample):
        cid = m["conditionId"]
        if ck.done(cid):
            continue
        if not cid.replace("0x", "").isalnum():
            raise ValueError("unexpected condition id format")
        if clock() > deadline:
            raise RuntimeBudgetExceeded("runtime budget reached. Progress is saved: run the same command "
                                        "again to resume.")
        check_budget(cfg.path("data"), budget_gb, extra_bytes=20_000_000)
        if len(gz_bytes) >= 10:   # project the final size from what was actually written
            projected = dir_size_bytes(cfg.path("data")) + sum(gz_bytes) / len(gz_bytes) * (total - len(gz_bytes))
            if projected > budget_gb * 1e9:
                raise BudgetExceeded(f"projected data size {projected / 1e9:.2f} GB exceeds the "
                                     f"{budget_gb} GB budget. Lower max_markets or max_trades_per_market.")
        fstats: dict = {}
        trades, truncated = fetch_trades(
            client, cid, sel["max_trades_per_market"], fstats,
            on_page=lambda n, i=i: meter.tick(f"trades: market {i + 1}/{total}, {n} fills so far"))
        keep = ("proxy_wallet", "side", "token_id", "condition_id", "size", "price", "timestamp",
                "outcome", "outcome_index", "transaction_hash")  # profile names/bios are NOT stored
        final = raw / "trades" / f"{cid}.jsonl.gz"
        tmp = final.with_name(final.name + ".tmp")
        with gzip.open(tmp, "wt") as f:
            for t in trades:
                f.write(json.dumps({k: t.get(k) for k in keep}) + "\n")
        tmp.replace(final)
        size = final.stat().st_size
        gz_bytes.append(size)
        ts = [t["timestamp"] for t in trades if t.get("timestamp") is not None]
        ck.mark(cid, {"rows": len(trades), "truncated": truncated, "gz_bytes": size, "pages": fstats["pages"],
                      "condition_mismatch": fstats["condition_mismatch"],
                      "first_ts": min(ts) if ts else None, "last_ts": max(ts) if ts else None})
        n_done = len(gz_bytes)
        est = sum(gz_bytes) / n_done * total / 1e6
        meter.tick(f"trades: market {i + 1}/{total}, est. final trades size {est:.0f} MB",
                   done=n_done, total=total)
    stats = client.stats()
    rows = [v for v in ck.data.values() if isinstance(v, dict)]
    summary = {"markets": total, "trade_rows": sum(v["rows"] for v in rows),
               "truncated_markets": sum(bool(v["truncated"]) for v in rows),
               "condition_mismatch_rows": sum(v.get("condition_mismatch", 0) for v in rows),
               "markets_without_trades": sum(v["rows"] == 0 for v in rows), "http": stats,
               "elapsed_seconds": round(meter.elapsed(), 1)}
    write_json_atomic(raw / "ingest_report.json", summary)
    meter.tick(f"done: {summary['trade_rows']} fills in {total} markets "
               f"({summary['truncated_markets']} truncated, {summary['markets_without_trades']} with no trades)",
               force=True)
    return raw
