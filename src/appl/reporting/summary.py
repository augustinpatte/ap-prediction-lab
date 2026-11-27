"""Derive headline facts from a saved campaign. Every number in the reports comes from here or from
the campaign file: nothing is typed in by hand."""
from __future__ import annotations

import json
from collections import Counter

import numpy as np
import polars as pl

from ..config import Config
from ..ingestion.storage import dir_size_bytes
from ..validation import gates


def load_campaign(cfg: Config, dataset: str = "marketlens") -> dict:
    suffix = "" if dataset == "marketlens" else f"_{dataset}"
    path = cfg.path("experiments", "results", f"campaign{suffix}.json")
    if not path.exists():
        raise FileNotFoundError("no campaign results yet: run `python -m appl run-experiments --profile initial`")
    return json.loads(path.read_text())


def _m(e, split, metric="net", key="mean"):
    return ((e.get("results", {}).get(split) or {}).get(metric) or {}).get(key)


def summarize(cfg: Config, c: dict) -> dict:
    experiments = c["experiments"]
    executed = [e for e in experiments if e["executed"]]
    min_cl = cfg.research["statistics"]["min_clusters_conclusive"]
    eligible = [e for e in executed if (_m(e, "development", "net", "clusters") or 0) >= min_cl]
    best_dev = max(eligible, key=lambda e: _m(e, "development"), default=None)
    val_ok = [e for e in executed if (_m(e, "validation", "net", "clusters") or 0) >= 10]
    best_val = max(val_ok, key=lambda e: _m(e, "validation"), default=None)

    gross_p = [_m(e, "development", "gross", "p") for e in executed]
    gross_p = [p for p in gross_p if p is not None]
    predictive = []
    for e in executed:
        q = (e.get("q") or {}).get("development_gross")
        lo = (_m(e, "validation", "gross", "ci") or [None, None])[0]
        if q is not None and q < 0.10 and (_m(e, "development", "gross") or 0) > 0 and lo is not None and lo > 0:
            predictive.append(e["experiment_id"])
        pr = e.get("predictive") or {}
        los = [((pr.get(s) or {}).get("brier_improvement_vs_mid_at_execution") or {}).get("ci", [None])[0]
               for s in ("development", "validation")]
        if all(x is not None and x > 0 for x in los):
            predictive.append(e["experiment_id"])
    statuses = [e["status"] for e in experiments]
    holdout_passed = False
    if c["holdout"].get("status") == "OPENED_ONCE":
        holdout_passed = any((r.get("net") or {}).get("ci", [None])[0] not in (None,) and r["net"]["ci"][0] > 0
                             for r in c["holdout"].get("results", {}).values())
    letter, text = gates.final_decision(statuses, bool(predictive),
                                        any((_m(e, "development") or 0) > 0 for e in eligible), holdout_passed)

    mde_net = [_m(e, "development", "net", "mde80") for e in eligible]
    mde_net = [x for x in mde_net if x is not None]
    primary = next((e for e in experiments if e["experiment_id"] == "S03-PRIMARY"), None)
    clusters_needed = None
    if primary and primary["executed"]:
        mde = _m(primary, "development", "net", "mde80")
        n = _m(primary, "development", "net", "clusters")
        if mde and n:
            clusters_needed = {f"{int(t * 100)}c": int(np.ceil(n * (mde / t) ** 2)) for t in (0.01, 0.02, 0.03)}
    costs = [e["results"]["development"].get("random_net") for e in executed]
    costs = [x for x in costs if x is not None]
    return {
        "decision": letter, "decision_text": text,
        "status_counts": dict(Counter(statuses)),
        "n_registered": len(experiments), "n_executed": len(executed),
        "families_implemented": len({e["family"] for e in experiments}),
        "families_executed": len({e["family"] for e in executed}),
        "n_eligible": len(eligible),
        "n_eligible_dev_net_positive": sum(_m(e, "development") > 0 for e in eligible),
        "n_dev_net_q_below_10": sum(((e.get("q") or {}).get("development_net") or 1) < 0.10 for e in executed),
        "n_dev_gross_q_below_10": sum(((e.get("q") or {}).get("development_gross") or 1) < 0.10 for e in executed),
        "n_gross_tests": len(gross_p), "n_gross_raw_p_below_05": sum(p < 0.05 for p in gross_p),
        "predictive_replicated": sorted(set(predictive)),
        "best_dev": best_dev, "best_val": best_val, "primary": primary,
        "median_mde80_net_eligible": float(np.median(mde_net)) if mde_net else None,
        "clusters_needed_primary": clusters_needed,
        "median_random_direction_net": float(np.median(costs)) if costs else None,
    }


def data_inventory(cfg: Config, dataset: str = "marketlens") -> dict:
    processed = cfg.path("data", "processed", dataset)
    markets = pl.read_parquet(processed / "markets.parquet")
    stats = json.loads((processed / "normalize_stats.json").read_text())
    orders = pl.concat([pl.scan_parquet(p) for p in sorted(processed.glob("orders_*.parquet"))])
    agg = orders.select(pl.col("t_ms").min().alias("first"), pl.col("t_ms").max().alias("last"),
                        pl.len().alias("orders"), pl.col("wallet").drop_nulls().n_unique().alias("wallets")
                        ).collect().row(0, named=True)
    rec_path = cfg.path("experiments", "manifests", "marketlens_reconciliation.json")
    quality_path = cfg.path("reports", "data_quality.json")
    iso = lambda ms: str(np.datetime64(int(ms), "ms"))[:19] + "Z"  # noqa: E731
    if not dataset.startswith("marketlens"):
        rec_path = quality_path.parent / "none"
        quality_path = cfg.path("reports", dataset, "data_quality.json")
    return {
        "markets": markets.height, "events_clusters": markets["cluster_id"].n_unique(),
        "trade_rows": stats.get("trade_rows", stats.get("raw", 0)), "taker_orders": agg["orders"],
        "book_observations": stats.get("observations", 0), "wallets": agg["wallets"],
        "first_trade_utc": iso(agg["first"]), "last_trade_utc": iso(agg["last"]),
        "categories": dict(markets.group_by("category").len().sort("category").iter_rows()),
        "chapters": dict(markets.group_by("chapter").len().sort("chapter").iter_rows()),
        "storage_bytes_data": dir_size_bytes(cfg.path("data")),
        "storage_bytes_raw": dir_size_bytes(cfg.path("data", "raw")),
        "storage_budget_gb": cfg.budgets.max_storage_gb,
        "reconciliation": json.loads(rec_path.read_text()) if rec_path.exists() else None,
        "quality": json.loads(quality_path.read_text()) if quality_path.exists() else None,
    }
