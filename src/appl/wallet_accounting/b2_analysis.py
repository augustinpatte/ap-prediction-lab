"""Analysis of dataset B2: maker/taker reconciliation, wallet accounting replay, coverage and cost report, and a
within-window accounting-persistence test. Everything is labelled with what it is: partial-sample accounting, never
exact wallet ROI, never forecasting skill."""
from __future__ import annotations

import glob
import gzip
import json
from collections import Counter, defaultdict
from pathlib import Path

import numpy as np
import polars as pl
from scipy import stats as sps

from ..config import Config
from . import ledger as L


def _read(path):
    return [json.loads(x) for x in gzip.open(path, "rt").read().splitlines() if x.strip()]


def reconciliation(cfg: Config) -> dict:
    d = cfg.path("data", "raw", "walletset_b2", "recon")
    markets = sorted({p.name.split(".")[0] for p in d.glob("*.all.jsonl.gz")})
    tot = Counter()
    wal_taker, wal_all, bal = set(), set(), []
    unmatched = 0
    per_market = []
    exec_vol = fills_vol = 0.0
    for cid in markets:
        all_rows, tk = _read(d / f"{cid}.all.jsonl.gz"), _read(d / f"{cid}.taker.jsonl.gz")
        lab = L.assign_roles(all_rows, tk)
        unmatched += lab[0].get("_unmatched_taker_rows", 0) if lab else 0
        rec = L.reconcile_transactions(lab)
        bal.append(rec)
        ex, wf = L.unique_executions(lab), L.wallet_fills(lab)
        exec_vol += float(ex["size"].sum())
        fills_vol += float(wf["size"].sum())
        wal_taker |= set(ex["taker"].to_list())
        wal_all |= set(wf["wallet"].to_list())
        tot.update(rows_all=len(all_rows), rows_taker=len(tk), tx=rec["transactions"], balanced=rec["balanced"],
                   unbalanced=rec["unbalanced"], multi=rec["not_exactly_one_taker"])
        per_market.append({"rows_all": len(all_rows), "rows_taker": len(tk), "worst_rel_err": rec["worst_relative_error"]})
    maker_only = wal_all - wal_taker
    return {"markets": len(markets), "rows_all_feed": tot["rows_all"], "rows_taker_feed": tot["rows_taker"],
            "all_over_taker_ratio": tot["rows_all"] / max(tot["rows_taker"], 1), "transactions": tot["tx"],
            "transactions_balanced": tot["balanced"], "transactions_unbalanced": tot["unbalanced"],
            "transactions_not_exactly_one_taker_row": tot["multi"], "unmatched_taker_rows_after_role_assignment": unmatched,
            "wallets_seen_as_taker": len(wal_taker), "wallets_seen_in_any_role": len(wal_all),
            "wallets_only_ever_maker_in_sample": len(maker_only),
            "share_of_wallets_missed_by_taker_only_feed": len(maker_only) / max(len(wal_all), 1),
            "unique_execution_volume_shares": exec_vol, "naive_both_sides_volume_shares": fills_vol,
            "naive_double_count_factor": fills_vol / max(exec_vol, 1e-9),
            "worst_relative_error_any_transaction": max((m["worst_rel_err"] for m in per_market), default=None),
            "api_exposes": {"role_field": False, "per_fill_id": False, "log_index": False, "block_number": False,
                            "transaction_hash": True, "timestamp_resolution_s": 1},
            "role_recovery_method": "multiset match of the taker_only feed inside the all-rows feed (exact sub-multiset verified)"}


def wallet_replays(cfg: Config) -> list[dict]:
    out = []
    for f in sorted(glob.glob(str(cfg.path("data", "raw", "walletset_b2", "wallets", "*.json.gz")))):
        d = json.load(gzip.open(f, "rt"))
        lab = L.assign_roles(d["trades_all"], d["trades_taker"]) if d["trades_all"] else []
        fills = [{"token_id": r["token_id"], "side": r["side"], "size": r["size"], "price": r["price"], "ts": r["timestamp"],
                  "role": r["role"], "tx": r["transaction_hash"], "condition_id": r["condition_id"]} for r in lab]
        ts = [r["ts"] for r in fills]
        t0 = min(ts) if ts else None
        win = {r["token_id"] for r in fills}
        redeem = {a["token_id"]: 1.0 for a in d["activity"] if a["type"] == "REDEEM" and a.get("token_id")}
        redeem_ts = {a["token_id"]: a["timestamp"] for a in d["activity"] if a["type"] == "REDEEM" and a.get("token_id")}
        rp = L.replay(fills, settlements=redeem, resolved_ts=redeem_ts)
        uses_sm = any(a["type"] in ("SPLIT", "MERGE", "CONVERSION") for a in d["activity"])
        comp = L.completeness(fills, any(d["truncated"].values()), rp, uses_sm)
        # API closed positions that BEGAN inside our fill window (first entry after the oldest fill we hold)
        inwin = [p for p in d["positions_closed"] if t0 and p["first_entry_at"] and p["first_entry_at"] >= t0 and p["token_id"] in win]
        api_realized = float(sum(p["realized_pnl"] for p in inwin))
        replay_tokens = {p["token_id"] for p in inwin}
        replay_realized = float(sum(rp["positions"][t].realized for t in replay_tokens if t in rp["positions"]))
        out.append({"wallet": d["wallet"], "n_trades": len(fills), "span_days": (max(ts) - t0) / 86400 if ts else 0,
                    "distinct_markets": len({r["condition_id"] for r in lab}), "truncated": any(d["truncated"].values()),
                    "maker_rows": sum(1 for r in lab if r["role"] == "maker"), "uses_split_merge": uses_sm,
                    "short_beyond_observed_shares": rp["short_beyond_observed_shares"], "completeness": comp["score"],
                    "replay_realized_pnl_observed": rp["realized_pnl_observed"], "deployed_cost_observed": rp["deployed_cost_observed"],
                    "api_positions_in_window": len(inwin), "api_realized_in_window": api_realized, "replay_same_tokens": replay_realized,
                    "positions": [{"t": p["last_event_at"], "pnl": p["realized_pnl"], "cost": p["total_cost_usdc"]} for p in d["positions_closed"]
                                  if p["last_event_at"] and p["total_cost_usdc"] and p["total_cost_usdc"] > 0]})
    return out


def persistence(wallets: list[dict], min_each_half: int = 100, B: int = 4000, seed: int = 0) -> dict:
    """ACCOUNTING persistence inside the sample window: return on observed cost in the EARLIER half of a wallet's closed
    positions versus the LATER half (disjoint markets, ordered by close time). Spearman across wallets with a wallet
    bootstrap. This is not forecasting skill: it includes market making, hedging and rebates are excluded."""
    a, b, used = [], [], []
    for w in wallets:
        ps = sorted(w["positions"], key=lambda p: p["t"])
        if len(ps) < 2 * min_each_half:
            continue
        mid = len(ps) // 2
        e, l = ps[:mid], ps[mid:]
        ra = sum(p["pnl"] for p in e) / sum(p["cost"] for p in e)
        rb = sum(p["pnl"] for p in l) / sum(p["cost"] for p in l)
        a.append(ra), b.append(rb), used.append(w["wallet"])
    n = len(a)
    if n < 5:
        return {"n_wallets": n, "status": "UNDERPOWERED"}
    rho, p = sps.spearmanr(a, b)
    rng = np.random.default_rng(seed)
    a_, b_ = np.array(a), np.array(b)
    draws = []
    for _ in range(B):
        i = rng.integers(0, n, n)
        if len(set(a_[i])) > 1 and len(set(b_[i])) > 1:
            draws.append(sps.spearmanr(a_[i], b_[i])[0])
    lo, hi = (np.quantile(draws, [0.025, 0.975]) if draws else (float('nan'), float('nan')))
    # minimum detectable correlation at 80% power, alpha 0.05 (Fisher z)
    mdc = float(np.tanh((1.96 + 0.84) / np.sqrt(max(n - 3, 1))))
    return {"n_wallets": n, "spearman_rho_early_vs_late": float(rho), "p": float(p), "bootstrap_ci": [float(lo), float(hi)],
            "min_detectable_correlation_80pct_power": mdc,
            "status": ("PERSISTENT_IN_SAMPLE_NOT_SKILL" if p < 0.05 else "NOT_DETECTED") + ("_SMALL_SAMPLE" if mdc > 0.3 else ""),
            "caution": "stable accounting returns of heavy wallets are consistent with a fixed strategy (liquidity provision, near-certain contract harvesting, rebates) and say nothing about forecasting skill or about copyability",
            "metric": "realized pnl / total cost of closed positions (accounting)",
            "window_note": "wallet windows are the NEWEST 3,000 positions of each wallet (about 1 to 5 weeks): a recent-window result only"}


def coverage_and_cost(cfg: Config, wallets: list[dict]) -> dict:
    d = cfg.path("data", "processed", "walletset")
    o = pl.read_parquet(d / "orders_polymarket.parquet", columns=["market_id", "wallet"]).filter(pl.col("wallet").is_not_null())
    mk = pl.read_parquet(d / "markets.parquet", columns=["market_id", "cluster_id"])
    ev = o.join(mk, on="market_id").group_by("wallet").agg(pl.col("cluster_id").n_unique().alias("events"), pl.len().alias("trades"))
    thresholds = {f"wallets_with_at_least_{k}_events": int((ev["events"] >= k).sum()) for k in (1, 2, 5, 10, 20)}
    spans = [w["span_days"] for w in wallets]
    ledger = json.loads(cfg.path("data", "download_ledger.json").read_text())
    b2_bytes = sum(e["bytes"] for e in ledger["entries"] if str(e["label"]).startswith("B2 "))
    n = max(len(wallets), 1)
    per_wallet_mb = b2_bytes / n / 1e6
    return {"dataset_B_wallets_total": int(ev.height), **thresholds, "B2_wallets_fetched": len(wallets),
            "B2_wallets_with_truncated_history": int(sum(w["truncated"] for w in wallets)),
            "B2_median_span_days": float(np.median(spans)) if spans else None, "B2_max_span_days": float(max(spans)) if spans else None,
            "B2_decoded_mb_per_wallet": per_wallet_mb, "B2_total_decoded_mb": b2_bytes / 1e6,
            "completeness_score_median": float(np.median([w["completeness"] for w in wallets])) if wallets else None,
            "share_wallets_with_split_merge_or_conversion": float(np.mean([w["uses_split_merge"] for w in wallets])) if wallets else None,
            "share_wallets_with_maker_rows": float(np.mean([w["maker_rows"] > 0 for w in wallets])) if wallets else None,
            "requirement_estimate": {
                "basis": "decoded MB per wallet for the NEWEST 3,000 rows of each of trades (two feeds), positions and activity; wallets in this cohort trade about 1,000 markets in five weeks",
                "wallets_with_5plus_events": thresholds.get("wallets_with_at_least_5_events"),
                "gb_for_all_5plus_wallets_with_a_9_month_window": round(thresholds.get("wallets_with_at_least_5_events", 0) * per_wallet_mb * (270 / max(np.median(spans), 1)) / 1000, 1) if spans else None,
                "note": "linear extrapolation in time; an order-of-magnitude figure, not a quote. Compare with the 5 GB total ceiling (about 1.8 GB left)."}}


def reconcile_replay(wallets: list[dict]) -> dict:
    rel = []
    for w in wallets:
        if w["api_positions_in_window"] >= 20 and abs(w["api_realized_in_window"]) > 1:
            rel.append((w["replay_same_tokens"] - w["api_realized_in_window"]) / abs(w["api_realized_in_window"]))
    return {"wallets_compared": len(rel), "median_relative_difference_replay_vs_api": float(np.median(rel)) if rel else None,
            "share_within_10pct": float(np.mean([abs(r) <= 0.10 for r in rel])) if rel else None,
            "interpretation": "difference comes from truncated windows, unknown starting inventory, split/merge basis and fee treatment; the API's own realized P&L convention is undocumented (ASSUMPTION)"}


def run(cfg: Config) -> dict:
    wallets = wallet_replays(cfg)
    out = {"reconciliation_sample": reconciliation(cfg), "coverage_and_cost": coverage_and_cost(cfg, wallets),
           "replay_vs_api_positions": reconcile_replay(wallets), "persistence_accounting_H03": persistence(wallets),
           "wallet_table_summary": {"n": len(wallets),
                                    "observed_partial_sample_pnl_usd_quantiles": {q: float(np.quantile([w["replay_realized_pnl_observed"] for w in wallets], q)) for q in (0.1, 0.5, 0.9)} if wallets else None},
           "conventions": "average cost, settlement from REDEEM activity, taker fee recomputed, starting inventory unknown (flagged), no exact ROI is reported"}
    return out
