"""The ONLY reader of dataset B outcomes (research period only)."""
from __future__ import annotations

import polars as pl


def load(cfg) -> pl.DataFrame:
    return pl.read_parquet(cfg.path("data", "processed", "walletset", "outcomes_research.parquet"))
