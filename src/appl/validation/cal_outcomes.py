"""The ONLY reader of V2 calibration outcomes (tested). Research outcomes only: the sealed final period
is stored apart under data/protected/ and is never opened here.

y_first = 1 when the FIRST listed outcome of the market won, 0 when the second won. Markets with any
other settlement (split, cancelled, unresolved) have no label and are excluded and counted, never imputed.
"""
from __future__ import annotations

import polars as pl

from ..priceset.build import OUTCOME_FILE, processed_dir


def load(cfg) -> pl.DataFrame:
    return pl.read_parquet(processed_dir(cfg) / OUTCOME_FILE, columns=["cid", "y_first", "status"])


def join_outcomes(cfg, obs: pl.DataFrame) -> tuple[pl.DataFrame, dict]:
    o = load(cfg)
    j = obs.join(o, on="cid", how="left")
    counts = {r["status"] or "missing": r["len"] for r in j.group_by("status").len().iter_rows(named=True)}
    return j.filter(pl.col("y_first").is_not_null()).with_columns(pl.col("y_first").cast(pl.Float64).alias("y")), counts
