"""Simulated execution against recorded order books. Nothing here can place an order.

Causality rule: a decision made at time t0 is filled on the FIRST book observation stamped
>= t0 + latency. Never on an earlier one (see normalization/marketlens.py for why an earlier
"latest known book" is optimistically biased in this data). The effective delay is therefore at
least the configured latency, and orders are rejected if no observation arrives in time.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import polars as pl

OK, NO_BOOK, CROSSED, SPREAD, NO_LIQUIDITY, LIMIT, MIN_SIZE = range(7)
REASONS = {OK: "filled", NO_BOOK: "no_book_in_time", CROSSED: "crossed_book", SPREAD: "spread_too_wide",
           NO_LIQUIDITY: "one_sided_book", LIMIT: "price_beyond_limit", MIN_SIZE: "below_min_size"}
HORIZONS_S = (60, 300, 1800)


@dataclass(frozen=True)
class ExecParams:
    latency_seconds: float = 2.0
    max_wait_seconds: float = 300.0
    max_spread: float = 0.10
    limit_offset: float = 0.05
    stake_usd: float = 25.0
    min_shares: float = 5.0
    liquidity_factor: float = 1.0


def walk_book(prices, sizes, stake_usd: float, limit_price: float, liquidity_factor: float) -> tuple[float, float]:
    """Buy a token against ascending ask `prices`. Returns (shares, cost). Never fills above the
    limit and never takes more than the displayed size times `liquidity_factor`."""
    shares = cost = 0.0
    remaining = stake_usd
    for p, s in zip(prices, sizes):
        if p > limit_price + 1e-9 or remaining <= 1e-9:
            break
        if not 0.0 < p < 1.0:
            continue
        take = min(s * liquidity_factor, remaining / p)
        if take <= 0:
            continue
        shares += take
        cost += take * p
        remaining -= take * p
    return shares, cost


class BookStore:
    """Per-market book observations, in chronological order."""

    def __init__(self, obs: pl.DataFrame):
        obs = obs.sort("market_id", "t_ms", maintain_order=True)
        self.m: dict[str, dict] = {}
        for key, g in obs.partition_by("market_id", as_dict=True, maintain_order=True).items():
            bid = g["bid"].to_numpy().astype(float)
            ask = g["ask"].to_numpy().astype(float)
            crossed = g["crossed"].to_numpy()
            mid = np.where(~crossed, (bid + ask) / 2.0, np.nan)
            self.m[key[0]] = {"t": g["t_ms"].to_numpy(), "bid": bid, "ask": ask, "crossed": crossed, "mid": mid,
                              "bid_px": g["bid_px"], "bid_sz": g["bid_sz"], "ask_px": g["ask_px"],
                              "ask_sz": g["ask_sz"]}

    def first_at_or_after(self, market: str, t_ms: np.ndarray) -> np.ndarray:
        return np.searchsorted(self.m[market]["t"], t_ms, side="left")

    def token_ladder(self, market: str, i: int, direction: int) -> tuple[list, list]:
        """Ascending asks of the token bought: YES asks, or NO asks (= 1 - YES bids)."""
        b = self.m[market]
        if direction == 1:
            return b["ask_px"][i].to_list(), b["ask_sz"][i].to_list()
        return [1.0 - p for p in b["bid_px"][i].to_list()], b["bid_sz"][i].to_list()


def simulate_one(store: BookStore, market: str, i: int, decision_ms: int, direction: int,
                 limit_price: float, p: ExecParams, stake_usd: float | None = None) -> tuple[int, float, float]:
    """(status, shares, cost) for one order against observation index i."""
    b = store.m[market]
    if i >= len(b["t"]) or b["t"][i] - decision_ms > p.max_wait_seconds * 1000:
        return NO_BOOK, 0.0, 0.0
    if b["t"][i] < decision_ms:
        raise AssertionError("causality violation: book observation precedes the decision time")
    bid, ask = b["bid"][i], b["ask"][i]
    if not (bid == bid and ask == ask):
        return NO_LIQUIDITY, 0.0, 0.0
    if b["crossed"][i]:
        return CROSSED, 0.0, 0.0
    if ask - bid > p.max_spread + 1e-9:
        return SPREAD, 0.0, 0.0
    px, sz = store.token_ladder(market, i, direction)
    stake = p.stake_usd if stake_usd is None else stake_usd
    shares, cost = walk_book(px, sz, stake, limit_price, p.liquidity_factor)
    if shares <= 0:
        return LIMIT, 0.0, 0.0
    if shares < p.min_shares - 1e-9:
        return MIN_SIZE, 0.0, 0.0
    return OK, shares, cost


def execution_table(features: pl.DataFrame, store: BookStore, p: ExecParams) -> dict[str, np.ndarray]:
    """For every order row: the decision observation, and a simulated fill for BOTH directions
    (suffix _yes buys YES, suffix _no buys NO). Arrays are indexed by the `row` column."""
    n = features.height
    out = {k: np.full(n, np.nan) for k in
           ("exec_mid", "exec_t", "fill_yes", "fill_no", "sh_yes", "sh_no", "cost_yes", "cost_no")
           + tuple(f"mid_h{h}" for h in HORIZONS_S) + tuple(f"t_h{h}" for h in HORIZONS_S)}
    out["status_yes"] = np.full(n, NO_BOOK, np.int8)
    out["status_no"] = np.full(n, NO_BOOK, np.int8)
    out["obs_idx"] = np.full(n, -1, np.int64)
    lat = int(round(p.latency_seconds * 1000))
    if lat < 1:
        raise ValueError("latency must be at least 1 ms")
    sub = features.select("row", "market_id", "t_ms", "last_px")
    for key, g in sub.partition_by("market_id", as_dict=True, maintain_order=True).items():
        m = key[0]
        if m not in store.m:
            continue
        b = store.m[m]
        rows = g["row"].to_numpy()
        t0 = g["t_ms"].to_numpy()
        last = g["last_px"].to_numpy()
        idx = store.first_at_or_after(m, t0 + lat)
        nobs = len(b["t"])
        ladders: dict[tuple, tuple] = {}
        for r, ti, i, lp in zip(rows.tolist(), t0.tolist(), idx.tolist(), last.tolist()):
            if i >= nobs or b["t"][i] - (ti + lat) > p.max_wait_seconds * 1000:
                continue
            out["obs_idx"][r] = i
            out["exec_t"][r] = b["t"][i]
            out["exec_mid"][r] = b["mid"][i]
            for direction, suffix in ((1, "yes"), (-1, "no")):
                token_last = lp if direction == 1 else 1.0 - lp
                bid, ask = b["bid"][i], b["ask"][i]
                if not (bid == bid and ask == ask):
                    status, sh, cost = NO_LIQUIDITY, 0.0, 0.0
                elif b["crossed"][i]:
                    status, sh, cost = CROSSED, 0.0, 0.0
                elif ask - bid > p.max_spread + 1e-9:
                    status, sh, cost = SPREAD, 0.0, 0.0
                else:
                    cached = ladders.get((i, direction))
                    if cached is None:
                        cached = ladders[(i, direction)] = store.token_ladder(m, i, direction)
                    sh, cost = walk_book(cached[0], cached[1], p.stake_usd, token_last + p.limit_offset,
                                         p.liquidity_factor)
                    status = LIMIT if sh <= 0 else MIN_SIZE if sh < p.min_shares - 1e-9 else OK
                out[f"status_{suffix}"][r] = status
                if status == OK:
                    out[f"sh_{suffix}"][r] = sh
                    out[f"cost_{suffix}"][r] = cost
                    out[f"fill_{suffix}"][r] = cost / sh
        ok = out["obs_idx"][rows] >= 0
        if ok.any():
            er = rows[ok]
            et = out["exec_t"][er]
            for h in HORIZONS_S:
                j = np.searchsorted(b["t"], et + h * 1000, side="left")
                good = j < nobs
                out[f"mid_h{h}"][er[good]] = b["mid"][j[good]]
                out[f"t_h{h}"][er[good]] = b["t"][j[good]]
    return out


def proxy_execution_table(features: pl.DataFrame, p: ExecParams, extra_slippage: float) -> dict[str, np.ndarray]:
    """For sources WITHOUT order books. NOT executable: the "fill" is the price another taker paid
    in the same direction after the delay, plus an assumed slippage. Results built on this are a
    preliminary signal study only."""
    n = features.height
    out = {k: np.full(n, np.nan) for k in
           ("exec_mid", "exec_t", "fill_yes", "fill_no", "sh_yes", "sh_no", "cost_yes", "cost_no")
           + tuple(f"mid_h{h}" for h in HORIZONS_S) + tuple(f"t_h{h}" for h in HORIZONS_S)}
    out["status_yes"] = np.full(n, NO_BOOK, np.int8)
    out["status_no"] = np.full(n, NO_BOOK, np.int8)
    out["obs_idx"] = np.full(n, -1, np.int64)
    lat = int(round(p.latency_seconds * 1000))
    sub = features.select("row", "market_id", "t_ms", "side", "last_px")
    for _key, g in sub.partition_by("market_id", as_dict=True, maintain_order=True).items():
        rows, t, side, px = (g[c].to_numpy() for c in ("row", "t_ms", "side", "last_px"))
        pos = {1: np.flatnonzero(side == 1), -1: np.flatnonzero(side == -1)}
        j_any = np.searchsorted(t, t + lat, side="left")
        for k, r in enumerate(rows):
            deadline = t[k] + lat + p.max_wait_seconds * 1000
            j = j_any[k]
            if j >= len(t) or t[j] > deadline:
                continue
            out["obs_idx"][r] = j
            out["exec_t"][r] = t[j]
            out["exec_mid"][r] = px[j]
            for direction, suffix in ((1, "yes"), (-1, "no")):
                cand = pos[direction]
                a = np.searchsorted(cand, j, side="left")
                if a >= len(cand) or t[cand[a]] > deadline:
                    continue
                token = px[cand[a]] if direction == 1 else 1.0 - px[cand[a]]
                fill = token + extra_slippage
                limit = (px[k] if direction == 1 else 1.0 - px[k]) + p.limit_offset
                if fill > limit + 1e-9 or fill >= 1.0:
                    out[f"status_{suffix}"][r] = LIMIT
                    continue
                out[f"status_{suffix}"][r] = OK
                out[f"fill_{suffix}"][r] = fill
                out[f"sh_{suffix}"][r] = p.stake_usd / fill
                out[f"cost_{suffix}"][r] = p.stake_usd
            for h in HORIZONS_S:
                jh = np.searchsorted(t, t[j] + h * 1000, side="left")
                if jh < len(t):
                    out[f"mid_h{h}"][r] = px[jh]
                    out[f"t_h{h}"][r] = t[jh]
    return out
