"""Dataset A: broad price-history and resolution data for the calibration engine (read-only, GET only).

Design is fixed in config/preregistration_v2.yaml (sampling_A). Summary:
  * Phase 1, listing: one Gamma /events/keyset request per (listing tag, UTC day of event end date),
    keeping the first K events in the API's default order. Selection never sees volume, liquidity,
    outcome, final price or close time.
  * Phase 2, history: CLOB /prices-history per selected market. Daily grid for the whole life of every
    selected market; hourly (14 days) and five-minute (2 days) windows before the scheduled end for the
    calibration subset. Events are processed in hash order, so a budget stop cannot be date- or
    outcome-dependent.
  * Events whose scheduled end falls in the sealed final period are written under data/protected/ and
    are never read by the research path.

Verified against the live service on 2026-11-27 (docs/api_verification.md): daily grid works for all
closed markets, hourly and finer grids only for windows up to about 14 days, grids are filled at every
interval, NO price = 1 - YES price on a sample.
ASSUMPTION (not documented): history prices are trade-derived.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import numpy as np
import threading
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from ..config import Config
from ..normalization.polymarket import parse_time_ms
from .http import AccessRefused, HTTPStatusError, ReadOnlyClient
from .progress import ProgressMeter
from .storage import BudgetExceeded, DownloadLedger, write_json_atomic

GAMMA = "https://gamma-api.polymarket.com"
CLOB = "https://clob.polymarket.com"

MARKET_KEYS = ("conditionId", "question", "outcomes", "outcomePrices", "clobTokenIds", "closed", "closedTime",
               "umaResolutionStatus", "startDate", "createdAt", "endDate", "negRisk", "groupItemTitle",
               "feesEnabled", "feeType")
EVENT_KEYS = ("id", "slug", "title", "startDate", "endDate", "negRisk", "enableNegRisk", "closed")


class RuntimeStop(RuntimeError):
    pass


def rank(seed: int, key: str) -> str:
    return hashlib.sha256(f"{seed}:{key}".encode()).hexdigest()


def day_slices(first: str, last: str) -> list[tuple[str, str, str]]:
    d, end = date.fromisoformat(first), date.fromisoformat(last)
    out = []
    while d <= end:
        nxt = d + timedelta(days=1)
        out.append((d.isoformat(), f"{d.isoformat()}T00:00:00Z", f"{nxt.isoformat()}T00:00:00Z"))
        d = nxt
    return out


def split_of(end_iso: str | None, splits: dict) -> str | None:
    """Pre-registered split by the event's scheduled end date (UTC)."""
    if not end_iso:
        return None
    day = str(end_iso)[:10]
    for name in ("development", "validation", "final"):
        lo, hi = splits[name]
        if lo <= day <= hi:
            return name
    return None


def category_of(tag_slugs: list[str], rule: list) -> str:
    tags = set(tag_slugs)
    for key, cat in rule:
        if key == "*" or key in tags:
            return cat
    return "other"


def slim_event(e: dict, cfg_samp: dict, seed: int) -> dict:
    tags = [t.get("slug") for t in (e.get("tags") or []) if t.get("slug")]
    out = {k: e[k] for k in EVENT_KEYS if k in e}
    out["tags"] = tags
    out["category"] = category_of(tags, cfg_samp["category_rule"])
    mk = [{k: m[k] for k in MARKET_KEYS if k in m} for m in (e.get("markets") or []) if m.get("conditionId")]
    mk.sort(key=lambda m: rank(seed, m["conditionId"]))
    cap, ncal = cfg_samp["markets_per_event_cap"], cfg_samp["calibration_subset_per_event"]
    out["n_markets_listed"] = len(mk)
    out["partial"] = len(mk) > cap
    mk = mk[:cap]
    for i, m in enumerate(mk):
        m["calib"] = i < ncal
        m["token_yes"], m["yes_no_labels"] = _first_token(m)
    out["markets"] = mk
    return out


def _first_token(m: dict) -> tuple[str | None, bool]:
    """(token of the FIRST listed outcome, whether the two labels are Yes, No in that order).

    Any two-outcome market is kept. For Yes/No markets the first outcome is YES. For named outcomes
    (teams, players) the first outcome is an arbitrary 'A' contract; both sides are tabulated in the
    calibration, so the arbitrary choice does not matter, but the flag is carried and reported."""
    try:
        outs = json.loads(m["outcomes"]) if isinstance(m.get("outcomes"), str) else list(m.get("outcomes") or [])
        toks = json.loads(m["clobTokenIds"]) if isinstance(m.get("clobTokenIds"), str) else list(m.get("clobTokenIds") or [])
    except (ValueError, TypeError, KeyError):
        return None, False
    if len(outs) != 2 or len(toks) != 2:
        return None, False
    return str(toks[0]), [str(o).lower() for o in outs] == ["yes", "no"]


# ---- phase 1: listing ------------------------------------------------------------------------------

def list_slice(client: ReadOnlyClient, tag: str, lo: str, hi: str, k: int) -> list[dict]:
    page = client.get_json(f"{GAMMA}/events/keyset", {"closed": "true", "limit": k, "tag_slug": tag,
                                                      "end_date_min": lo, "end_date_max": hi})
    items = page.get("events")
    if items is None:
        raise ValueError(f"unexpected Gamma events response keys {sorted(page)}: the schema changed")
    ms_lo, ms_hi = parse_time_ms(lo), parse_time_ms(hi)
    rows = []
    for e in items:     # the window is a selection rule: never let a server quirk widen it
        t = parse_time_ms(e.get("endDate"))
        if t is not None and ms_lo <= t < ms_hi:
            rows.append(e)
    return rows


def _dirs(cfg: Config) -> dict:
    return {"research": cfg.path("data", "raw", "priceset"), "protected": cfg.path("data", "protected", "priceset")}


def _bucket(split: str) -> str:
    return "protected" if split == "final" else "research"


def run_listing(cfg: Config, client: ReadOnlyClient, meter: ProgressMeter, deadline: float) -> dict:
    p2 = cfg.prereg_v2
    samp = p2["sampling_A"]
    dirs = _dirs(cfg)
    for d in dirs.values():
        d.mkdir(parents=True, exist_ok=True)
    ck_file = dirs["research"] / "listing_checkpoint.json"
    ck = json.loads(ck_file.read_text()) if ck_file.exists() else {}
    seen_ids: set[str] = set()
    for d in dirs.values():
        f = d / "events.jsonl"
        if f.exists():
            seen_ids |= {json.loads(x)["id"] for x in f.read_text().splitlines() if x.strip()}
    slices = day_slices(*samp["window_scheduled_end"])
    tags = samp["listing_tags_and_K"]
    total = len(slices) * len(tags)
    done = sum(1 for _ in ck)
    stats = {"slices": total, "events_written": 0, "events_duplicate": 0, "events_no_split": 0,
             "events_no_markets": 0, "slices_empty": 0}
    for day, lo, hi in slices:
        for tag, k in tags.items():
            key = f"{day}|{tag}"
            if key in ck:
                continue
            if time.monotonic() > deadline:
                raise RuntimeStop("runtime budget reached during listing. Run the same command to resume.")
            events = list_slice(client, tag, lo, hi, k)
            stats["slices_empty"] += not events
            for e in events:
                eid = str(e["id"])
                if eid in seen_ids:
                    stats["events_duplicate"] += 1
                    continue
                split = split_of(e.get("endDate"), p2["splits_A"])
                if split is None:
                    stats["events_no_split"] += 1
                    continue
                se = slim_event(e, samp, cfg.seed)
                if not se["markets"]:
                    stats["events_no_markets"] += 1
                    continue
                se["split"] = split
                se["listing_tag"] = tag
                with (dirs[_bucket(split)] / "events.jsonl").open("a") as f:
                    f.write(json.dumps(se) + "\n")
                seen_ids.add(eid)
                stats["events_written"] += 1
            ck[key] = [str(e["id"]) for e in events]
            done += 1
            if done % 25 == 0:
                write_json_atomic(ck_file, ck)
            meter.tick(f"listing: slice {done}/{total} ({day} {tag}), {len(seen_ids)} events", done=done, total=total)
    write_json_atomic(ck_file, ck)
    write_json_atomic(dirs["research"] / "listing_stats.json", stats)
    return stats


# ---- phase 2: history ------------------------------------------------------------------------------

def fetch_series(client: ReadOnlyClient, token: str, params: dict) -> dict:
    """One prices-history GET. A 400 is recorded, not retried and not worked around."""
    try:
        r = client.get_json(f"{CLOB}/prices-history", {"market": token, **params})
    except HTTPStatusError as exc:
        return {"error": exc.response.status_code, "pts": []}
    hist = r.get("history") if isinstance(r, dict) else None
    if hist is None:
        raise ValueError(f"unexpected prices-history response: {str(r)[:100]}")
    return {"pts": [[int(h["t"]), float(h["p"])] for h in hist]}


def history_path(cfg: Config, split: str, cid: str) -> Path:
    return _dirs(cfg)[_bucket(split)] / "series" / f"{cid}.json.gz"


def _fetch_market(client: ReadOnlyClient, e: dict, m: dict) -> dict:
    tok = m.get("token_yes")
    if not tok:
        return {"cid": m["conditionId"], "no_token": True}
    end_ts = (parse_time_ms(m.get("endDate")) or parse_time_ms(e.get("endDate"))) // 1000
    doc = {"cid": m["conditionId"], "E": end_ts, "daily": fetch_series(client, tok, {"interval": "max", "fidelity": 1440})}
    if m.get("calib"):
        doc["hourly"] = fetch_series(client, tok, {"startTs": end_ts - 14 * 86400, "endTs": end_ts, "fidelity": 60})
        doc["five"] = fetch_series(client, tok, {"startTs": end_ts - 2 * 86400, "endTs": end_ts, "fidelity": 5})
    return doc


def run_history(cfg: Config, client: ReadOnlyClient, meter: ProgressMeter, deadline: float,
                byte_limit: int, workers: int = 4) -> dict:
    """Daily grid for every sampled market, hourly and five-minute windows for the calibration subset.
    A few worker threads share ONE client, so the request pace limit applies to the total."""
    from concurrent.futures import ThreadPoolExecutor
    dirs = _dirs(cfg)
    events = []
    for d in dirs.values():
        f = d / "events.jsonl"
        if f.exists():
            events += [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
    events.sort(key=lambda e: rank(cfg.seed, str(e["id"])))     # hash order: a budget stop is not date-dependent
    jobs = [(e, m) for e in events for m in e["markets"] if not history_path(cfg, e["split"], m["conditionId"]).exists()]
    stats = {"markets_total": sum(len(e["markets"]) for e in events), "to_fetch": len(jobs), "fetched": 0,
             "no_token": 0, "errors": 0, "fine_requests": 0}
    start_bytes = client.bytes_downloaded
    state = {"consecutive_errors": 0, "stop": None}

    def work(job):
        e, m = job
        if state["stop"] or time.monotonic() > deadline:
            state["stop"] = state["stop"] or "runtime budget reached during history. Run the same command to resume."
            return
        if client.bytes_downloaded - start_bytes > byte_limit:
            state["stop"] = state["stop"] or (f"dataset A history budget of {byte_limit / 1e9:.2f} GB reached "
                                              "(events are processed in hash order, so the stopping point is not selective)")
            return
        doc = _fetch_market(client, e, m)
        bad = [k for k in ("daily", "hourly", "five") if k in doc and isinstance(doc[k], dict) and doc[k].get("error")]
        stats["errors"] += bool(bad)
        stats["no_token"] += bool(doc.get("no_token"))
        stats["fine_requests"] += 2 * bool(m.get("calib") and not doc.get("no_token"))
        state["consecutive_errors"] = state["consecutive_errors"] + 1 if bad else 0
        if state["consecutive_errors"] >= 25:
            state["stop"] = "25 consecutive prices-history errors: the endpoint changed or is refusing"
            return
        out = history_path(cfg, e["split"], m["conditionId"])
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + f".{threading.get_ident()}.tmp")
        with gzip.open(tmp, "wt") as f:
            f.write(json.dumps(doc))
        tmp.replace(out)
        stats["fetched"] += 1
        meter.tick(f"history: {stats['fetched']}/{len(jobs)} markets", done=stats["fetched"], total=len(jobs))

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, jobs))
    write_json_atomic(dirs["research"] / "history_stats.json", stats)
    if state["stop"]:
        if "budget of" in state["stop"]:
            raise BudgetExceeded(state["stop"])
        raise RuntimeStop(state["stop"])
    return stats


def ingest(cfg: Config, client: ReadOnlyClient | None = None, progress=print, phases=("listing", "history")) -> dict:
    p2 = cfg.prereg_v2
    budget_gb = p2["sampling_A"]["resource_budget"]["dataset_A_download_max_gb"]
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    left = ledger.remaining(cfg.budgets.max_download_gb)
    if left <= 0:
        raise BudgetExceeded("the project-wide download budget is used up")
    client = client or ReadOnlyClient(cfg.research.get("v2_requests_per_second", 8))
    start = client.bytes_downloaded
    used_A = sum(e["bytes"] for e in ledger.entries if str(e["label"]).startswith("priceset"))
    a_left = int(budget_gb * 1e9) - used_A
    if a_left <= 0:
        raise BudgetExceeded(f"dataset A already used its {budget_gb} GB")
    client.max_download_bytes = min(client.max_download_bytes, start + left, start + a_left)
    meter = ProgressMeter(progress, client, cfg.path("data"), cfg.budgets.max_storage_gb)
    deadline = time.monotonic() + cfg.budgets.max_runtime_minutes * 60
    out: dict = {}
    try:
        if "listing" in phases:
            out["listing"] = run_listing(cfg, client, meter, deadline)
            progress(f"listing done: {out['listing']}")
        if "history" in phases:
            out["history"] = run_history(cfg, client, meter, deadline, client.max_download_bytes - start)
            progress(f"history done: {out['history']}")
    finally:
        ledger.add("priceset ingest", client.bytes_downloaded - start,
                   f"requests={client.requests_made} retries={client.retries}")
    return out


def verify_complement(cfg: Config, client: ReadOnlyClient | None = None, n: int = 40) -> dict:
    """Live check of the assumption NO price = 1 - YES price, on the first n markets of dataset A by hash rank.
    Compares the daily grid of both tokens at identical timestamps. Tiny download (about 3 KB per token)."""
    f = cfg.path("data", "raw", "priceset", "events.jsonl")
    ms = [m for x in f.read_text().splitlines() if x.strip() for m in json.loads(x)["markets"] if m.get("token_yes")]
    ms.sort(key=lambda m: rank(cfg.seed, m["conditionId"]))
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    client = client or ReadOnlyClient(cfg.research.get("v2_requests_per_second", 8))
    start, devs, pts, checked = client.bytes_downloaded, [], 0, 0
    try:
        for m in ms[:n]:
            toks = json.loads(m["clobTokenIds"]) if isinstance(m["clobTokenIds"], str) else list(m["clobTokenIds"])
            a = fetch_series(client, toks[0], {"interval": "max", "fidelity": 1440})["pts"]
            b = fetch_series(client, toks[1], {"interval": "max", "fidelity": 1440})["pts"]
            da, db = dict(a), dict(b)
            common = sorted(set(da) & set(db))
            if not common:
                continue
            checked += 1
            pts += len(common)
            devs += [abs(da[t] + db[t] - 1.0) for t in common]
    finally:
        ledger.add("priceset complement check", client.bytes_downloaded - start)
    d = np.array(devs) if devs else np.array([np.nan])
    out = {"markets_checked": checked, "grid_points_compared": pts, "max_abs_deviation": float(np.nanmax(d)),
           "share_within_0.005": float(np.mean(d <= 0.005)), "share_within_0.02": float(np.mean(d <= 0.02))}
    write_json_atomic(cfg.path("data", "raw", "priceset", "complement_check.json"), out)
    return out
