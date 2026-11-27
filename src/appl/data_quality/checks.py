"""Data quality report and per-market completeness scores. Outcome-blind except for one
integrity check (label mapping) that is run on NON-final markets only."""
from __future__ import annotations

import json
from pathlib import Path

import polars as pl

from ..normalization.marketlens import load_orders


def market_quality(processed: Path) -> pl.DataFrame:
    orders = load_orders(processed)
    two_sided = (pl.col("pre_bid").is_not_null() & pl.col("pre_ask").is_not_null() & ~pl.col("pre_crossed"))
    side_ok = (pl.when(pl.col("side") == 1).then(pl.col("vwap") >= pl.col("pre_ask") - 1e-9)
               .otherwise(pl.col("vwap") <= pl.col("pre_bid") + 1e-9))
    per_order = orders.group_by("market_id").agg(
        pl.len().alias("orders"),
        pl.col("pre_crossed").mean().alias("share_crossed"),
        two_sided.fill_null(False).mean().alias("share_two_sided_uncrossed"),
        two_sided.fill_null(False).sum().alias("n_two_sided"),
        side_ok.filter(two_sided).sum().alias("n_side_consistent"),
    )
    obs_files = sorted(processed.glob("obs_*.parquet"))
    has_books = bool(obs_files)
    if has_books:
        obs = pl.concat([pl.read_parquet(p, columns=["market_id", "t_ms"]) for p in obs_files])
    else:
        obs = pl.DataFrame(schema={"market_id": pl.Utf8, "t_ms": pl.Int64})
    per_obs = obs.sort(["market_id", "t_ms"]).group_by("market_id", maintain_order=True).agg(
        pl.len().alias("observations"),
        pl.col("t_ms").diff().max().alias("max_gap_ms"),
    )
    markets = pl.read_parquet(processed / "markets.parquet", columns=["market_id", "chapter", "category"])
    q = markets.join(per_order, on="market_id", how="left").join(per_obs, on="market_id", how="left")
    q = q.with_columns(pl.col("orders").fill_null(0), pl.col("observations").fill_null(0))
    if not has_books:  # trades-only: "quotes" are the previous trade price, so nothing is two-sided
        q = q.with_columns(pl.lit(0, pl.UInt32).alias("n_two_sided"), pl.lit(0, pl.UInt32).alias("n_side_consistent"),
                           pl.lit(1.0).alias("share_two_sided_uncrossed"))
        return q.with_columns(((pl.col("orders") / 50).clip(0, 1)).alias("completeness_score"))
    return q.with_columns(
        (pl.col("share_two_sided_uncrossed").fill_null(0)
         * (pl.col("orders") / 50).clip(0, 1)).alias("completeness_score"))


def outcome_mapping_check(processed: Path) -> dict:
    """Does the YES label mapping agree with decisive final prints? (research splits only)"""
    out = pl.read_parquet(processed / "outcomes_research.parquet").filter(pl.col("status") == "resolved")
    last = (load_orders(processed).sort(["market_id", "t_ms", "seq"]).group_by("market_id")
            .agg(pl.col("last_px").last()))
    j = out.join(last, on="market_id").filter((pl.col("last_px") - 0.5).abs() >= 0.4)
    agree = int(((j["last_px"] > 0.5) == (j["y"] == 1)).sum())
    return {"checked": j.height, "agree": agree, "disagree": j.height - agree}


def run(processed: Path, report_dir: Path) -> dict:
    q = market_quality(processed)
    q.write_parquet(processed / "market_quality.parquet")
    orders = load_orders(processed)
    outcomes = pl.read_parquet(processed / "outcomes_research.parquet")
    total = int(q["orders"].sum())
    summary = {
        "markets": q.height,
        "markets_without_orders": int((q["orders"] == 0).sum()),
        "orders": total,
        "share_orders_crossed_book": float(orders["pre_crossed"].mean()),
        "share_side_consistent_two_sided_books": (
            float(q["n_side_consistent"].sum() / q["n_two_sided"].sum()) if q["n_two_sided"].sum() else None),
        "median_completeness": float(q["completeness_score"].median()),
        "research_outcome_status": dict(outcomes.group_by("status").len().iter_rows()),
        "outcome_mapping_check_research_splits": outcome_mapping_check(processed),
        "by_chapter": q.group_by("chapter").agg(
            pl.len().alias("markets"), pl.col("orders").sum(),
            (pl.col("share_crossed") * pl.col("orders")).sum().alias("crossed_orders"),
            pl.when(pl.col("n_two_sided").sum() > 0)
            .then(pl.col("n_side_consistent").sum() / pl.col("n_two_sided").sum())
            .alias("share_side_consistent"),
            pl.col("completeness_score").median()).sort("chapter").to_dicts(),
    }
    chk = summary["outcome_mapping_check_research_splits"]
    summary["passes_gate_a"] = bool(chk["checked"] and chk["agree"] / chk["checked"] >= 0.97)
    report_dir.mkdir(parents=True, exist_ok=True)
    (report_dir / "data_quality.json").write_text(json.dumps(summary, indent=2))
    return summary
