"""Dataset B: deep wallet-accounting sample (read-only GET, taker-side trades).

Markets come from dataset A's calibration subset (research events only, never the sealed final period),
ranked by sha256(seed:conditionId) inside category quotas from config/preregistration_v2.yaml.
Trades use the live-verified fetcher of ingestion/polymarket.py. Truncated markets are flagged and are
excluded later because their oldest trades (hence wallet histories) are missing.

The output follows the layout that normalization/polymarket.py already reads
(markets.json, checkpoint.json, trades/<cid>.jsonl.gz), so the verified normalizer is reused unchanged.
"""
from __future__ import annotations

import gzip
import json
import time

from ..config import Config
from . import polymarket as pm
from .http import ReadOnlyClient
from .priceset import rank
from .progress import ProgressMeter
from .storage import BudgetExceeded, Checkpoint, DownloadLedger, write_json_atomic

OTHERS = "others"


def select_markets(cfg: Config) -> list[dict]:
    """Slim market records (normalizer format) in rank order inside the category quotas."""
    q = cfg.prereg_v2["wallet_study"]["market_selection_quotas"]
    f = cfg.path("data", "raw", "priceset", "events.jsonl")
    events = [json.loads(x) for x in f.read_text().splitlines() if x.strip()]
    pool = []
    for e in events:
        assert e["split"] != "final"
        for m in e["markets"]:
            if not m.get("calib") or not m.get("token_yes"):
                continue
            slim = {k: m[k] for k in pm.SLIM_KEYS if k in m}
            slim["events"] = [{"id": e["id"], "slug": e.get("slug"), "title": e.get("title")}]
            slim["tags"] = [{"slug": t} for t in e.get("tags", [])]
            slim["negRisk"] = bool(e.get("negRisk"))
            slim["_category"] = e["category"]
            slim["_split"] = e["split"]
            pool.append(slim)
    pool.sort(key=lambda m: rank(cfg.seed, m["conditionId"]))
    taken, out = {k: 0 for k in q}, []
    for m in pool:
        key = m["_category"] if m["_category"] in ("sports", "crypto", "politics") else OTHERS
        if taken[key] < q[key]:
            taken[key] += 1
            out.append(m)
    return out


def ingest(cfg: Config, client: ReadOnlyClient | None = None, progress=print) -> dict:
    ws = cfg.prereg_v2["wallet_study"]
    raw = cfg.path("data", "raw", "walletset")
    (raw / "trades").mkdir(parents=True, exist_ok=True)
    sample_file = raw / "markets.json"
    if sample_file.exists():
        sample = json.loads(sample_file.read_text())
    else:
        sample = select_markets(cfg)
        write_json_atomic(sample_file, sample)
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    left = ledger.remaining(cfg.budgets.max_download_gb)
    used_B = sum(e["bytes"] for e in ledger.entries if str(e["label"]).startswith("walletset"))
    b_left = int(ws["dataset_B_download_max_gb"] * 1e9) - used_B
    if left <= 0 or b_left <= 0:
        raise BudgetExceeded("dataset B budget used up")
    client = client or ReadOnlyClient(cfg.research.get("v2_requests_per_second", 8))
    start = client.bytes_downloaded
    client.max_download_bytes = min(client.max_download_bytes, start + left, start + b_left)
    meter = ProgressMeter(progress, client, cfg.path("data"), cfg.budgets.max_storage_gb)
    ck = Checkpoint(raw / "checkpoint.json")
    max_trades = ws["trades_cap_pages"] * pm.TRADES_PAGE
    deadline = time.monotonic() + cfg.budgets.max_runtime_minutes * 60
    keep = ("proxy_wallet", "side", "token_id", "condition_id", "size", "price", "timestamp", "outcome",
            "outcome_index", "transaction_hash")
    try:
        for i, m in enumerate(sample):
            cid = m["conditionId"]
            if ck.done(cid):
                continue
            if time.monotonic() > deadline:
                raise pm.RuntimeBudgetExceeded("runtime budget reached. Run the same command to resume.")
            fstats: dict = {}
            trades, truncated = pm.fetch_trades(client, cid, max_trades, fstats,
                                                on_page=lambda n, i=i: meter.tick(
                                                    f"trades: market {i + 1}/{len(sample)}, {n} fills",
                                                    done=i, total=len(sample)))
            final = raw / "trades" / f"{cid}.jsonl.gz"
            tmp = final.with_name(final.name + ".tmp")
            with gzip.open(tmp, "wt") as f:
                for t in trades:
                    f.write(json.dumps({k: t.get(k) for k in keep}) + "\n")
            tmp.replace(final)
            ts = [t["timestamp"] for t in trades if t.get("timestamp") is not None]
            ck.mark(cid, {"rows": len(trades), "truncated": truncated, "gz_bytes": final.stat().st_size,
                          "pages": fstats["pages"], "condition_mismatch": fstats["condition_mismatch"],
                          "first_ts": min(ts) if ts else None, "last_ts": max(ts) if ts else None})
    finally:
        ledger.add("walletset ingest", client.bytes_downloaded - start, f"requests={client.requests_made}")
    rows = [v for v in ck.data.values() if isinstance(v, dict)]
    summary = {"markets_selected": len(sample), "markets_done": len(rows), "trade_rows": sum(v["rows"] for v in rows),
               "truncated_markets": sum(bool(v["truncated"]) for v in rows),
               "markets_without_trades": sum(v["rows"] == 0 for v in rows),
               "bytes_downloaded_this_run": client.bytes_downloaded - start}
    write_json_atomic(raw / "ingest_report.json", summary)
    return summary
