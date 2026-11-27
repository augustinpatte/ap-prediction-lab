"""Canonical, source-agnostic schema.

Design rule: market METADATA and market OUTCOMES live in different tables. Strategy and
feature code receives metadata only, so an outcome cannot leak into a signal by accident.

All prices are in YES-token terms. `side` = +1 means the taker bought YES exposure,
-1 means the taker bought NO exposure (sold YES). All times are UTC epoch milliseconds.
"""
from __future__ import annotations

import polars as pl

LEVELS = 10

MARKETS_SCHEMA = {
    "market_id": pl.Utf8, "source": pl.Utf8, "chapter": pl.Utf8, "condition_id": pl.Utf8,
    "series": pl.Utf8, "category": pl.Utf8, "event_label": pl.Utf8, "cluster_id": pl.Utf8,
    "group_id": pl.Utf8, "question": pl.Utf8, "yes_label": pl.Utf8, "no_label": pl.Utf8,
    "open_ms": pl.Int64, "scheduled_close_ms": pl.Int64,
}

OUTCOMES_SCHEMA = {"market_id": pl.Utf8, "y": pl.Int8, "resolved_ms": pl.Int64, "status": pl.Utf8}

ORDERS_SCHEMA = {
    "market_id": pl.Utf8, "t_ms": pl.Int64, "seq": pl.Int64, "side": pl.Int8, "n_fills": pl.Int32,
    "shares": pl.Float64, "vwap": pl.Float64, "last_px": pl.Float64, "notional": pl.Float64,
    "pre_bid": pl.Float64, "pre_ask": pl.Float64, "pre_depth5_bid": pl.Float64,
    "pre_depth5_ask": pl.Float64, "pre_crossed": pl.Boolean,
    "wallet": pl.Utf8, "tx_hash": pl.Utf8,
}

OBS_SCHEMA = {
    "market_id": pl.Utf8, "t_ms": pl.Int64, "bid": pl.Float64, "ask": pl.Float64,
    "depth5_bid": pl.Float64, "depth5_ask": pl.Float64, "crossed": pl.Boolean,
    "bid_px": pl.List(pl.Float64), "bid_sz": pl.List(pl.Float64),
    "ask_px": pl.List(pl.Float64), "ask_sz": pl.List(pl.Float64),
}


class SchemaError(ValueError):
    pass


def validate(df: pl.DataFrame, schema: dict, name: str) -> pl.DataFrame:
    missing = [c for c in schema if c not in df.columns]
    if missing:
        raise SchemaError(f"{name}: missing columns {missing}")
    wrong = [(c, str(df.schema[c]), str(t)) for c, t in schema.items() if df.schema[c] != t]
    if wrong:
        raise SchemaError(f"{name}: wrong dtypes {wrong}")
    return df.select(list(schema))
