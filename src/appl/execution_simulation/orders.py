"""Order-level execution simulator for the V3 pipeline (audit defect H).

One buy order, one recorded book snapshot, explicit reasons for every rejection. It never uses a book stamped
before max(signal_ts, information_available_ts) + latency, never fills above the price ceiling, never takes more
than the displayed size (times a liquidity factor), and reports partial fills instead of assuming completion.

The ceiling applies to EVERY level taken (the marginal price), hence also to the average: a share priced above
the model's value has negative expected value even if the blended average still looks acceptable.
Price ceiling = the highest acceptable entry price from the model (see entry_models.pricing). If the first
accessible ask is above it, the opportunity is REJECTED, never filled at an older price.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .evidence import L3
from .fees import taker_fee

FILLED, PARTIAL, REJECTED = "filled", "partial", "rejected"


@dataclass(frozen=True)
class OrderSpec:
    decision_ts_ms: int              # when the model could first act (>= every input's availability time)
    stake_usd: float
    price_ceiling: float             # maximum acceptable marginal entry price per share (fees excluded)
    latency_ms: int = 2000
    max_wait_ms: int = 300_000       # a snapshot later than this after decision+latency is "no book in time"
    max_spread: float = 0.10
    min_fill_fraction: float = 0.5   # below this share of the stake the order is rejected as too small
    min_shares: float = 5.0
    liquidity_factor: float = 1.0
    fee_rate: float = 0.05
    fee_multiplier: float = 1.0


@dataclass
class Fill:
    status: str
    reason: str
    book_ts_ms: int | None = None
    best_bid: float | None = None
    best_ask: float | None = None
    available_shares_at_ceiling: float = 0.0
    shares: float = 0.0
    avg_price: float | None = None
    fee: float = 0.0
    cost_usd: float = 0.0            # notional + fee
    evidence: str = L3


def _reject(reason, **kw) -> Fill:
    return Fill(REJECTED, reason, **kw)


def simulate_buy(spec: OrderSpec, book_ts_ms, bid_px, bid_sz, ask_px, ask_sz) -> Fill:
    """Buy at the ASK ladder of one snapshot. `ask_px` ascending. Returns a Fill (possibly rejected)."""
    ts = np.asarray(book_ts_ms)
    earliest = spec.decision_ts_ms + spec.latency_ms
    if ts is None or np.size(ts) == 0:
        return _reject("no_book")
    ts = int(ts)
    if ts < earliest:
        raise AssertionError("causality violation: snapshot stamped before decision time + latency")
    if ts - earliest > spec.max_wait_ms:
        return _reject("no_book_in_time", book_ts_ms=ts)
    ask_px, ask_sz = list(ask_px), list(ask_sz)
    bid_px = list(bid_px)
    best_bid = max(bid_px) if bid_px else None
    if not ask_px or not any(s > 0 for s in ask_sz):
        return _reject("no_depth", book_ts_ms=ts, best_bid=best_bid)
    order = np.argsort(ask_px, kind="stable")                     # never trust the input order
    px, sz = np.asarray(ask_px, float)[order], np.asarray(ask_sz, float)[order]
    best_ask = float(px[0])
    if best_bid is not None and best_bid >= best_ask:
        return _reject("crossed_book", book_ts_ms=ts, best_bid=best_bid, best_ask=best_ask)
    if best_bid is not None and best_ask - best_bid > spec.max_spread + 1e-9:
        return _reject("spread_too_wide", book_ts_ms=ts, best_bid=best_bid, best_ask=best_ask)
    if best_ask > spec.price_ceiling + 1e-9:
        return _reject("ask_above_ceiling", book_ts_ms=ts, best_bid=best_bid, best_ask=best_ask)
    shares = cost = 0.0
    avail = 0.0
    remaining = spec.stake_usd
    for p, s in zip(px, sz):
        if not (0.0 < p < 1.0) or s <= 0:
            continue
        take = min(s * spec.liquidity_factor, remaining / p)
        if take <= 0:
            break
        if p > spec.price_ceiling + 1e-9:
            break
        avail += s * spec.liquidity_factor
        if remaining <= 1e-12:
            continue
        shares += take
        cost += take * p
        remaining -= take * p
    if shares <= 0:
        return _reject("no_fill_within_ceiling", book_ts_ms=ts, best_bid=best_bid, best_ask=best_ask)
    if shares < spec.min_shares - 1e-9:
        return _reject("below_min_size", book_ts_ms=ts, best_bid=best_bid, best_ask=best_ask,
                       available_shares_at_ceiling=avail)
    avg = cost / shares
    if cost < spec.min_fill_fraction * spec.stake_usd - 1e-9:
        return _reject("insufficient_depth", book_ts_ms=ts, best_bid=best_bid, best_ask=best_ask,
                       available_shares_at_ceiling=avail)
    fee = taker_fee(shares, avg, spec.fee_rate, spec.fee_multiplier)
    full = cost >= spec.stake_usd - 1e-6
    return Fill(FILLED if full else PARTIAL, "filled" if full else "partial_depth_limited", ts, best_bid, best_ask,
                avail, shares, avg, fee, cost + fee)


def first_snapshot_index(book_ts_ms: np.ndarray, spec: OrderSpec) -> int | None:
    """Index of the first snapshot stamped at or after decision + latency (timestamps need not be sorted)."""
    t = np.asarray(book_ts_ms)
    order = np.argsort(t, kind="stable")
    i = int(np.searchsorted(t[order], spec.decision_ts_ms + spec.latency_ms, side="left"))
    return int(order[i]) if i < len(t) else None
