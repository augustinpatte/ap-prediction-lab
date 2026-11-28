"""Dataset B2 (V3): participant records for accounting. Read-only GET through ingestion/http.py.

Two bounded parts, both fixed in config/preregistration_v3.yaml (datasets.B2_wallet_sample):
  1. reconciliation sample: whole markets fetched BOTH ways (taker_only=true and taker_only=false) so that the role of
     every row can be recovered and per-transaction balance checked (the API has no role field and no fill id).
  2. wallet sample: wallets seen in dataset B with at least 5 distinct events, chosen by sha256(seed:wallet) rank, never
     by profit, win rate or size. Per wallet: all-rows trades, taker-only trades, closed positions and non-trade
     activity, each capped by pages; hitting a cap marks the wallet `truncated` (history incomplete).
Personal profile fields returned by the API (name, pseudonym, bio, images) are discarded at download time."""
from __future__ import annotations

import gzip
import json
from pathlib import Path

import polars as pl

from ..config import Config
from .http import ReadOnlyClient
from .priceset import rank
from .storage import DownloadLedger, write_json_atomic

DATA = "https://data-api.polymarket.com"
TRADE_KEEP = ("proxy_wallet", "side", "token_id", "condition_id", "size", "price", "timestamp", "outcome_index", "transaction_hash")
POS_KEEP = ("proxy_wallet", "token_id", "condition_id", "current_size", "avg_price", "entry_cost_usdc", "entry_fees_usdc",
            "total_cost_usdc", "realized_pnl", "total_pnl", "status", "redeemable", "negative_risk", "end_date",
            "last_event_at", "first_entry_at", "outcome_index", "event_id", "total_size", "current_price")
ACT_KEEP = ("proxy_wallet", "timestamp", "condition_id", "type", "size", "usdc_size", "transaction_hash", "price", "token_id", "side")
NON_TRADE = "SPLIT,MERGE,REDEEM,REWARD,CONVERSION,MAKER_REBATE,TAKER_REBATE,YIELD,MIGRATION"


def b2_dir(cfg: Config) -> Path:
    return cfg.path("data", "raw", "walletset_b2")


def paged(client: ReadOnlyClient, path: str, params: dict, max_pages: int, keep: tuple, key_ok=None) -> tuple[list[dict], bool]:
    rows, cursor, pages, seen = [], None, 0, set()
    while True:
        p = dict(params, limit=1000)
        if cursor:
            p["cursor"] = cursor
        page = client.get_json(f"{DATA}{path}", p)
        data = page["data"] if isinstance(page, dict) else page
        rows += [{k: r.get(k) for k in keep} for r in data if key_ok is None or key_ok(r)]
        pages += 1
        pg = (page.get("pagination") or {}) if isinstance(page, dict) else {}
        cursor = pg.get("next_cursor")
        if pg.get("has_more") is False:
            return rows, False
        if not cursor:
            # A claimed continuation or a full unpaginated page cannot establish completeness.
            return rows, bool(pg.get("has_more") is True or len(data) >= 1000)
        if cursor in seen or not data:
            return rows, True
        seen.add(cursor)
        if pages >= max_pages:
            return rows, True


def _dump(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def reconciliation_sample(cfg: Config, client: ReadOnlyClient, n_markets: int = 30, min_rows: int = 50, max_rows: int = 2000,
                          progress=print) -> dict:
    ck = json.loads(cfg.path("data", "raw", "walletset", "checkpoint.json").read_text())
    cand = [(k, v["rows"]) for k, v in ck.items() if isinstance(v, dict) and min_rows <= v["rows"] <= max_rows and not v["truncated"]]
    cand.sort(key=lambda kv: rank(cfg.seed, kv[0]))
    out = {"markets": [], "unmatched_taker_rows": 0}
    for cid, _n in cand[:n_markets]:
        f_all = b2_dir(cfg) / "recon" / f"{cid}.all.jsonl.gz"
        if f_all.exists():
            continue
        rows_all, t1 = paged(client, "/v2/trades", {"condition": cid, "taker_only": "false"}, 40, TRADE_KEEP,
                             lambda r, c=cid: str(r.get("condition_id", "")).lower() == c.lower())
        rows_tk, t2 = paged(client, "/v2/trades", {"condition": cid, "taker_only": "true"}, 40, TRADE_KEEP,
                            lambda r, c=cid: str(r.get("condition_id", "")).lower() == c.lower())
        _dump(f_all, rows_all)
        _dump(b2_dir(cfg) / "recon" / f"{cid}.taker.jsonl.gz", rows_tk)
        out["markets"].append({"cid": cid, "all_rows": len(rows_all), "taker_rows": len(rows_tk), "truncated": t1 or t2})
        progress(f"recon sample {len(out['markets'])}/{n_markets}: {len(rows_all)} all rows, {len(rows_tk)} taker rows")
    return out


def wallet_cohort(cfg: Config, n_wallets: int, min_events: int = 5) -> list[str]:
    d = cfg.path("data", "processed", "walletset")
    o = pl.read_parquet(d / "orders_polymarket.parquet", columns=["market_id", "wallet"]).filter(pl.col("wallet").is_not_null())
    mk = pl.read_parquet(d / "markets.parquet", columns=["market_id", "cluster_id"])
    ev = o.join(mk, on="market_id").group_by("wallet").agg(pl.col("cluster_id").n_unique().alias("events"))
    pool = ev.filter(pl.col("events") >= min_events)["wallet"].to_list()
    pool.sort(key=lambda w: rank(cfg.seed, w))
    return pool[:n_wallets]


def wallet_histories(cfg: Config, client: ReadOnlyClient, n_wallets: int, pages: dict, byte_limit: int, progress=print) -> dict:
    cohort = wallet_cohort(cfg, n_wallets)
    start = client.bytes_downloaded
    done, stats = 0, {"cohort": len(cohort), "fetched": 0, "truncated_any": 0}
    for w in cohort:
        if client.bytes_downloaded - start > byte_limit:
            stats["stopped"] = "byte budget"
            break
        target = b2_dir(cfg) / "wallets" / f"{w}.json.gz"
        if target.exists():
            continue
        t_all, tr1 = paged(client, "/v2/trades", {"user": w, "start": 1, "taker_only": "false"}, pages["trades"], TRADE_KEEP)
        t_tk, tr2 = paged(client, "/v2/trades", {"user": w, "start": 1, "taker_only": "true"}, pages["trades"], TRADE_KEEP)
        pos, tr3 = paged(client, "/v2/positions", {"user": w, "status": "CLOSED", "sort_by": "TIMESTAMP"}, pages["positions"], POS_KEEP)
        act, tr4 = paged(client, "/v2/activity", {"user": w, "type": NON_TRADE, "start": 1}, pages["activity"], ACT_KEEP)
        doc = {"wallet": w, "trades_all": t_all, "trades_taker": t_tk, "positions_closed": pos, "activity": act,
               "truncated": {"trades_all": tr1, "trades_taker": tr2, "positions": tr3, "activity": tr4}}
        target.parent.mkdir(parents=True, exist_ok=True)
        with gzip.open(target, "wt") as f:
            f.write(json.dumps(doc))
        stats["fetched"] += 1
        stats["truncated_any"] += bool(tr1 or tr2 or tr3 or tr4)
        done += 1
        progress(f"wallet {done}/{len(cohort)}: trades={len(t_all)} taker={len(t_tk)} positions={len(pos)} activity={len(act)} MB={(client.bytes_downloaded - start) / 1e6:.0f}")
    return stats


def run(cfg: Config, client: ReadOnlyClient | None = None, progress=print, n_markets: int = 30, n_wallets: int = 60,
        pages: dict | None = None) -> dict:
    pages = pages or {"trades": 3, "positions": 3, "activity": 2}
    budget = int(cfg.prereg_v3["datasets"]["B2_wallet_sample"]["download_budget_gb"] * 1e9)
    ledger = DownloadLedger(cfg.path("data", "download_ledger.json"))
    left = ledger.remaining(cfg.budgets.max_download_gb)
    used = sum(e["bytes"] for e in ledger.entries if str(e["label"]).startswith("B2 "))
    client = client or ReadOnlyClient(cfg.research.get("v2_requests_per_second", 8))
    start = client.bytes_downloaded
    limit = min(left, budget - used)
    client.max_download_bytes = min(client.max_download_bytes, start + limit)
    out = {}
    try:
        out["reconciliation"] = reconciliation_sample(cfg, client, n_markets, progress=progress)
        out["wallets"] = wallet_histories(cfg, client, n_wallets, pages, limit - (client.bytes_downloaded - start), progress)
    finally:
        ledger.add("B2 ingest", client.bytes_downloaded - start, f"requests={client.requests_made}")
    write_json_atomic(b2_dir(cfg) / "ingest_report.json", out)
    return out
