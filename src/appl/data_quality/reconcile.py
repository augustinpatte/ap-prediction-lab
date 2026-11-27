"""Check processed observations against their sources, without reusing the normalization code.

1. A hash sample of markets is re-read from the raw files and totals are compared exactly.
2. Bitcoin Up/Down outcomes are compared with the sign of the Binance move over each window.
   This is an APPROXIMATE external check: the markets are not settled on this tape, so
   near-flat windows can legitimately disagree. Research splits only.

Neither check reaches Polymarket or the chain, which were not accessible.
"""
from __future__ import annotations

import csv
import hashlib
import json
from datetime import datetime
from pathlib import Path

import numpy as np
import polars as pl
import pyarrow.parquet as pq

from ..config import Config
from ..normalization.marketlens import load_orders


def raw_vs_processed(raw: Path, processed: Path, seed: int, n: int = 60) -> dict:
    files = sorted(raw.glob("*/history-*-compact.parquet"))
    pick = sorted(files, key=lambda p: hashlib.sha256(f"{seed}:{p.name}".encode()).hexdigest())[:n]
    orders = load_orders(processed)
    totals = {r["market_id"]: r for r in orders.group_by("market_id").agg(
        pl.col("n_fills").sum().alias("fills"), pl.col("shares").sum().alias("shares"),
        (pl.col("vwap") * pl.col("shares")).sum().alias("value")).iter_rows(named=True)}
    mismatches, rows_checked = [], 0
    for path in pick:
        market_id = path.name[len("history-"):-len("-compact.parquet")]
        t = pq.read_table(path, columns=["event_type", "price", "size"])
        kind = np.array(t.column("event_type").to_pylist(), dtype=object)
        is_trade = kind == "trade"
        price = np.array([float(x) for x, k in zip(t.column("price").to_pylist(), is_trade) if k])
        size = np.array([float(x) for x, k in zip(t.column("size").to_pylist(), is_trade) if k])
        rows_checked += len(price)
        got = totals.get(market_id, {"fills": 0, "shares": 0.0, "value": 0.0})
        if (got["fills"] != len(price) or not np.isclose(got["shares"], size.sum(), rtol=1e-9)
                or not np.isclose(got["value"], float(np.dot(price, size)), rtol=1e-9)):
            mismatches.append(market_id)
    return {"markets_sampled": len(pick), "raw_trade_rows_checked": rows_checked, "mismatching_markets": mismatches}


def btc_outcomes_vs_binance(raw: Path, processed: Path) -> dict:
    folders = list(raw.glob("bitcoin-*"))
    if not folders:
        return {"available": False}
    folder = folders[0]
    tape = pq.read_table(folder / "reference-BTC.parquet")
    ts = tape.column("timestamp").to_numpy()
    px = np.array(tape.column("price").to_pylist(), dtype=float)
    order = np.argsort(ts, kind="stable")
    ts, px = ts[order], px[order]
    outcomes = {r["market_id"]: r["y"] for r in
                pl.read_parquet(processed / "outcomes_research.parquet").iter_rows(named=True)
                if r["y"] is not None}
    ms = lambda s: int(datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp() * 1000)  # noqa: E731
    agree = disagree = 0
    disagree_moves, all_moves = [], []
    with (folder / "markets.csv").open(newline="") as f:
        for row in csv.DictReader(f):
            if row["market_id"] not in outcomes:
                continue
            a, b = ms(row["open_time"]), ms(row["close_time"])
            if a < ts[0] - 1000 or b > ts[-1] + 1000:
                continue
            start = px[min(np.searchsorted(ts, a, side="left"), len(px) - 1)]
            end = px[max(np.searchsorted(ts, b, side="left") - 1, 0)]
            move_bp = abs(end / start - 1) * 1e4
            all_moves.append(move_bp)
            if int(end >= start) == outcomes[row["market_id"]]:
                agree += 1
            else:
                disagree += 1
                disagree_moves.append(move_bp)
    total = agree + disagree
    return {"available": True, "checked": total, "agree": agree, "disagree": disagree,
            "share_agree": agree / total if total else None,
            "median_abs_move_bp_all": float(np.median(all_moves)) if all_moves else None,
            "median_abs_move_bp_disagreements": float(np.median(disagree_moves)) if disagree_moves else None,
            "note": "approximate check against a different price source than the one used for settlement"}


def run(cfg: Config) -> dict:
    raw = cfg.path("data", "raw", "marketlens")
    processed = cfg.path("data", "processed", "marketlens")
    out = {"raw_vs_processed": raw_vs_processed(raw, processed, cfg.seed),
           "btc_vs_binance": btc_outcomes_vs_binance(raw, processed)}
    cfg.path("reports", "reconciliation.json").write_text(json.dumps(out, indent=2))
    return out
