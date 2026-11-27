"""Load a normalized dataset and build its cached, outcome-blind feature and execution tables."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import polars as pl

from ..config import Config
from ..execution_simulation.fills import BookStore, ExecParams, execution_table, proxy_execution_table
from ..features.build import build_features
from ..ingestion.storage import sha256_file
from ..normalization.marketlens import load_obs, load_orders
from ..wallets.history import add_wallet_features, has_wallets
from .splits import build_split_manifest


@dataclass
class Dataset:
    name: str
    processed: Path
    markets: pl.DataFrame
    features: pl.DataFrame
    splits: pl.DataFrame
    outcomes: pl.DataFrame          # research splits only
    store: BookStore | None
    obs: pl.DataFrame | None
    manifest: dict
    feature_version: str
    wallets: bool

    @property
    def classification(self) -> str:
        return ("EXECUTION_SIMULATED_ON_RECORDED_BOOKS" if self.store is not None
                else "PRELIMINARY_SIGNAL_STUDY (no order books: fills are NOT executable)")


def exec_params(cfg: Config, **overrides) -> ExecParams:
    b = cfg.execution.base
    base = dict(latency_seconds=b.latency_seconds, max_wait_seconds=b.max_wait_seconds, max_spread=b.max_spread,
                limit_offset=b.limit_offset, stake_usd=b.reference_stake_usd, min_shares=b.min_shares,
                liquidity_factor=b.liquidity_factor)
    base.update(overrides)
    return ExecParams(**base)


def execution_for(cfg: Config, ds: Dataset, **overrides) -> dict:
    p = exec_params(cfg, **overrides)
    if ds.store is None:
        return proxy_execution_table(ds.features, p, cfg.execution.no_book["extra_slippage"])
    return execution_table(ds.features, ds.store, p)


def _code_version(cfg: Config) -> str:
    h = hashlib.sha256()
    for rel in ("features/build.py", "wallets/history.py"):
        h.update(sha256_file(Path(__file__).resolve().parents[1] / rel).encode())
    h.update(str(cfg.research["signals"]).encode())
    return h.hexdigest()[:12]


def manifest_path(cfg: Config, name: str) -> Path:
    suffix = "" if name == "marketlens" else f"_{name}"
    return cfg.path("experiments", "manifests", f"split_manifest{suffix}.json")


def protected_dir(cfg: Config, name: str) -> Path:
    return cfg.path("data", "protected") if name == "marketlens" else cfg.path("data", "protected", name)


def trades_as_observations(orders: pl.DataFrame) -> pl.DataFrame:
    """Trades-only sources: the previous trade price stands in for both quotes."""
    return orders.select("market_id", "t_ms", pl.col("pre_bid").alias("bid"), pl.col("pre_ask").alias("ask"),
                         pl.col("pre_crossed").alias("crossed"))


def build(cfg: Config, name: str = "marketlens", progress=print) -> Dataset:
    processed = cfg.path("data", "processed", name)
    if not (processed / "markets.parquet").exists():
        raise FileNotFoundError(f"dataset '{name}' is not normalized yet: run `python -m appl ingest` first")
    manifest = build_split_manifest(cfg, processed, protected_dir(cfg, name), manifest_path(cfg, name))
    markets = pl.read_parquet(processed / "markets.parquet")
    splits = pl.read_parquet(processed / "splits.parquet")
    outcomes = pl.read_parquet(processed / "outcomes_research.parquet")
    obs_files = list(processed.glob("obs_*.parquet"))
    obs = load_obs(processed) if obs_files else None
    version = f"{manifest['dataset_version']}-{_code_version(cfg)}"
    cache = processed / f"features_{version}.parquet"
    if cache.exists():
        features = pl.read_parquet(cache)
    else:
        progress("  building point-in-time features ...")
        s = cfg.research["signals"]
        orders = load_orders(processed)
        feature_obs = obs if obs is not None else trades_as_observations(orders)
        features = build_features(markets, orders, feature_obs, s["percentile_window"], s["min_prior_orders"],
                                  s["vol_reference_window"])
        features.write_parquet(cache, compression="zstd")
    wallets = has_wallets(features)
    if wallets:
        # Wallet skill may only learn from outcomes the research path is allowed to see.
        features = add_wallet_features(features, outcomes)
    store = BookStore(obs) if obs is not None else None
    if not np.array_equal(features["row"].to_numpy(), np.arange(features.height)):
        raise AssertionError("feature row index is not contiguous")
    return Dataset(name, processed, markets, features, splits, outcomes, store, obs, manifest, version, wallets)
