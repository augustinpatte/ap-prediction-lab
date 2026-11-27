"""Build dataset B tables: verified normalizer, point-in-time features, wallet skill, abnormal behaviour.

Splits are those of dataset A (by the event's scheduled end date). Dataset B holds research-period events
only. Outcomes are read through validation/wallet_outcomes.py, never here."""
from __future__ import annotations

from pathlib import Path

import polars as pl

from ..config import Config
from ..features.build import build_features
from ..normalization import polymarket as norm
from ..priceset.build import processed_dir as priceset_dir
from ..validation.dataset import trades_as_observations
from .abnormal import add_abnormal_features
from .history import add_wallet_features


def processed(cfg: Config) -> Path:
    return cfg.path("data", "processed", "walletset")


def build(cfg: Config, progress=print) -> dict:
    out = processed(cfg)
    stats = norm.normalize(cfg.path("data", "raw", "walletset"), out, progress)
    (out / "outcomes_all.parquet").replace(out / "outcomes_research.parquet")
    a = pl.read_parquet(priceset_dir(cfg) / "markets.parquet").select(pl.col("cid").alias("market_id"), "split")
    mk = pl.read_parquet(out / "markets.parquet")
    splits = mk.select("market_id", "cluster_id").join(a, on="market_id", how="left")
    if splits["split"].null_count():
        raise AssertionError("dataset B contains markets that are not research-period markets of dataset A")
    splits.write_parquet(out / "splits.parquet")
    orders = pl.read_parquet(out / "orders_polymarket.parquet")
    s = cfg.research["signals"]
    progress("  building point-in-time features ...")
    feats = build_features(mk, orders, trades_as_observations(orders), s["percentile_window"], s["min_prior_orders"],
                           s["vol_reference_window"])
    from ..validation.wallet_outcomes import load as load_outcomes
    feats = add_wallet_features(feats, load_outcomes(cfg))
    feats = add_abnormal_features(feats)
    feats.write_parquet(out / "trades_features.parquet", compression="zstd")
    progress(f"  dataset B: {feats.height} trades, {feats['wallet'].n_unique()} wallets, {mk.height} markets")
    return stats
