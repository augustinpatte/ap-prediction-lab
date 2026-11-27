"""Dataset A2 (V3): the same sampling design as dataset A, applied to a window no V2 step ever saw.

Design, window and byte budget are fixed in config/preregistration_v3.yaml (datasets.A2) and, for the
listing tags, K values, caps and category rule, in preregistration_v2.yaml sampling_A (reused unchanged).
Every event of A2 belongs to one split, "a2_independent_test". Outcomes are written by priceset/build.py to
data/processed/priceset_a2/outcomes_research.parquet and can be read ONLY through v3/a2_gate.py, which refuses
unless a frozen candidate manifest exists. Read-only GET through ingestion/http.py.
"""
from __future__ import annotations

import gzip
import json
import threading
import time
from pathlib import Path

from ..config import Config
from . import priceset as P
from .http import ReadOnlyClient
from .progress import ProgressMeter
from .storage import BudgetExceeded, DownloadLedger, write_json_atomic

NAME = "priceset_a2"
SPLIT = "a2_independent_test"


def raw_dir(cfg: Config) -> Path:
    return cfg.path("data", "raw", NAME)


def run_listing(cfg: Config, client: ReadOnlyClient, meter: ProgressMeter, deadline: float) -> dict:
    samp = cfg.prereg_v2["sampling_A"]
    lo_day, hi_day = cfg.prereg_v3["datasets"]["A2"]["scheduled_end_window"]
    d = raw_dir(cfg)
    d.mkdir(parents=True, exist_ok=True)
    ck_file = d / "listing_checkpoint.json"
    ck = json.loads(ck_file.read_text()) if ck_file.exists() else {}
    seen = set()
    for f in (d / "events.jsonl", cfg.path("data", "raw", "priceset", "events.jsonl"),
              cfg.path("data", "protected", "priceset", "events.jsonl")):
        if f.exists():       # only event ids are read: no outcome and no price
            seen |= {json.loads(x)["id"] for x in f.read_text().splitlines() if x.strip()}
    slices, tags = P.day_slices(lo_day, hi_day), samp["listing_tags_and_K"]
    total, done = len(slices) * len(tags), len(ck)
    stats = {"slices": total, "events_written": 0, "events_duplicate": 0, "events_no_markets": 0, "slices_empty": 0}
    for day, lo, hi in slices:
        for tag, k in tags.items():
            key = f"{day}|{tag}"
            if key in ck:
                continue
            if time.monotonic() > deadline:
                raise P.RuntimeStop("runtime budget reached during A2 listing. Run the same command to resume.")
            events = P.list_slice(client, tag, lo, hi, k)
            stats["slices_empty"] += not events
            for e in events:
                eid = str(e["id"])
                if eid in seen:
                    stats["events_duplicate"] += 1
                    continue
                se = P.slim_event(e, samp, cfg.seed)
                if not se["markets"]:
                    stats["events_no_markets"] += 1
                    continue
                se["split"], se["listing_tag"] = SPLIT, tag
                with (d / "events.jsonl").open("a") as f:
                    f.write(json.dumps(se) + "\n")
                seen.add(eid)
                stats["events_written"] += 1
            ck[key] = [str(e["id"]) for e in events]
            done += 1
            if done % 25 == 0:
                write_json_atomic(ck_file, ck)
            meter.tick(f"A2 listing: slice {done}/{total} ({day} {tag}), {len(seen)} ids", done=done, total=total)
    write_json_atomic(ck_file, ck)
    write_json_atomic(d / "listing_stats.json", stats)
    return stats


def run_history(cfg: Config, client: ReadOnlyClient, meter: ProgressMeter, deadline: float, byte_limit: int,
                workers: int = 4) -> dict:
    from concurrent.futures import ThreadPoolExecutor
    d = raw_dir(cfg)
    events = [json.loads(x) for x in (d / "events.jsonl").read_text().splitlines() if x.strip()]
    events.sort(key=lambda e: P.rank(cfg.seed, str(e["id"])))          # hash order: a budget stop is not selective
    path = lambda cid: d / "series" / f"{cid}.json.gz"
    jobs = [(e, m) for e in events for m in e["markets"] if not path(m["conditionId"]).exists()]
    stats = {"markets_total": sum(len(e["markets"]) for e in events), "to_fetch": len(jobs), "fetched": 0, "errors": 0,
             "no_token": 0}
    start = client.bytes_downloaded
    state = {"stop": None, "consec": 0}

    def work(job):
        e, m = job
        if state["stop"] or time.monotonic() > deadline:
            state["stop"] = state["stop"] or "runtime budget reached during A2 history. Run the same command to resume."
            return
        if client.bytes_downloaded - start > byte_limit:
            state["stop"] = state["stop"] or f"A2 history budget of {byte_limit / 1e9:.2f} GB reached"
            return
        doc = P._fetch_market(client, e, m)
        bad = [k for k in ("daily", "hourly", "five") if isinstance(doc.get(k), dict) and doc[k].get("error")]
        stats["errors"] += bool(bad)
        stats["no_token"] += bool(doc.get("no_token"))
        state["consec"] = state["consec"] + 1 if bad else 0
        if state["consec"] >= 25:
            state["stop"] = "25 consecutive prices-history errors: the endpoint changed or is refusing"
            return
        out = path(m["conditionId"])
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + f".{threading.get_ident()}.tmp")
        with gzip.open(tmp, "wt") as f:
            f.write(json.dumps(doc))
        tmp.replace(out)
        stats["fetched"] += 1
        meter.tick(f"A2 history: {stats['fetched']}/{len(jobs)} markets", done=stats["fetched"], total=len(jobs))

    with ThreadPoolExecutor(max_workers=workers) as ex:
        list(ex.map(work, jobs))
    write_json_atomic(d / "history_stats.json", stats)
    if state["stop"]:
        raise (BudgetExceeded if "budget of" in state["stop"] else P.RuntimeStop)(state["stop"])
    return stats


def ingest(cfg: Config, client: ReadOnlyClient | None = None, progress=print, phases=("listing", "history")) -> dict:
    budget = int(cfg.prereg_v3["datasets"]["A2"]["download_budget_gb"] * 1e9)
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    left = ledger.remaining(cfg.budgets.max_download_gb)
    used = sum(e["bytes"] for e in ledger.entries if str(e["label"]).startswith("A2 "))
    if left <= 0 or budget - used <= 0:
        raise BudgetExceeded("A2 or project-wide download budget used up")
    client = client or ReadOnlyClient(cfg.research.get("v2_requests_per_second", 8))
    start = client.bytes_downloaded
    client.max_download_bytes = min(client.max_download_bytes, start + left, start + budget - used)
    meter = ProgressMeter(progress, client, cfg.path("data"), cfg.budgets.max_storage_gb)
    deadline = time.monotonic() + cfg.budgets.max_runtime_minutes * 60
    out = {}
    try:
        if "listing" in phases:
            out["listing"] = run_listing(cfg, client, meter, deadline)
            progress(f"A2 listing done: {out['listing']}")
        if "history" in phases:
            out["history"] = run_history(cfg, client, meter, deadline, client.max_download_bytes - start)
            progress(f"A2 history done: {out['history']}")
    finally:
        ledger.add("A2 ingest", client.bytes_downloaded - start, f"requests={client.requests_made} retries={client.retries}")
    return out
