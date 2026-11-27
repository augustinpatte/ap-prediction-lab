"""S18: consistency of mutually exclusive, exhaustive bucket markets.

A group qualifies only if it contains both open-ended buckets in its question texts (checked
without looking at outcomes). Exactly one leg should pay 1, so:
  sum(YES asks) < 1      -> buying every YES leg costs less than the fixed payout of 1
  sum(YES bids) > 1      -> buying every NO leg costs less than the fixed payout of n - 1
Apparent violations computed from the LAST KNOWN books may be stale. Every leg is therefore
executed causally on its first book after detection + latency. Unfilled legs leave the filled legs
held to settlement (leg risk is counted, not assumed away).
"""
from __future__ import annotations

import re

import numpy as np
import polars as pl

from ..execution_simulation.fees import taker_fee
from ..execution_simulation.fills import BookStore, ExecParams

VARIANTS = [(side, m) for side in ("allyes", "allno") for m in (0.0, 0.02, 0.05)]
_LOW = re.compile(r"(<\s*\$?\d|or below|or lower|or less|less than)", re.I)
_HIGH = re.compile(r"(>\s*\$?\d|or above|or higher|or more|greater than)", re.I)


def qualifying_groups(markets: pl.DataFrame) -> dict[str, list[str]]:
    out = {}
    g = markets.filter(pl.col("group_id").is_not_null())
    for key, df in g.partition_by("group_id", as_dict=True).items():
        qs = df["question"].to_list()
        if len(qs) >= 5 and any(_LOW.search(q) for q in qs) and any(_HIGH.search(q) for q in qs):
            out[key[0]] = sorted(df["market_id"].to_list())
    return out


def buy_shares(prices, sizes, shares_wanted: float, factor: float) -> tuple[float, float]:
    got = cost = 0.0
    for p, s in zip(prices, sizes):
        take = min(s * factor, shares_wanted - got)
        if take <= 0:
            break
        got += take
        cost += take * p
    return got, cost


def detect(store: BookStore, legs: list[str], side: str, margin: float, step_s: int = 60, cooldown_s: int = 300):
    start = max(store.m[m]["t"][0] for m in legs)
    end = min(store.m[m]["t"][-1] for m in legs)
    grid = np.arange(start, end, step_s * 1000)
    cols = []
    for m in legs:
        b = store.m[m]
        i = np.searchsorted(b["t"], grid, side="right") - 1
        q = b["ask"][i] if side == "allyes" else b["bid"][i]
        cols.append(np.where(b["crossed"][i], np.nan, q))
    total = np.sum(np.vstack(cols), axis=0)  # NaN if any leg has no quote
    hit = total < 1 - margin - 1e-9 if side == "allyes" else total > 1 + margin + 1e-9
    times, last = [], None
    for t in grid[np.nan_to_num(hit, nan=0).astype(bool)]:
        if last is None or t - last >= cooldown_s * 1000:
            times.append(int(t))
            last = t
    return times


def simulate_basket(store: BookStore, legs, side, t0, outcomes: dict, fee_rate: float, p: ExecParams,
                    shares: float = 10.0, fee_multiplier: float = 1.0) -> dict | None:
    decision = t0 + int(p.latency_seconds * 1000)
    cost = fees = payoff = 0.0
    filled_legs = 0
    for m in legs:
        y, resolved = outcomes[m]
        b = store.m[m]
        i = int(np.searchsorted(b["t"], decision, side="left"))
        if i >= len(b["t"]) or b["t"][i] - decision > p.max_wait_seconds * 1000 or b["t"][i] >= resolved:
            continue
        if b["crossed"][i]:
            continue
        direction = 1 if side == "allyes" else -1
        px, sz = store.token_ladder(m, i, direction)
        got, c = buy_shares(px, sz, shares, p.liquidity_factor)
        if got <= 0:
            continue
        cost += c
        fees += taker_fee(got, c / got, fee_rate, fee_multiplier)
        payoff += got * (y if direction == 1 else 1 - y)
        filled_legs += int(got >= shares - 1e-9)
    if cost == 0:
        return None
    return {"complete": filled_legs == len(legs), "cost": cost, "fees": fees, "payoff": payoff,
            "net_per_basket_share": (payoff - cost - fees) / shares}
