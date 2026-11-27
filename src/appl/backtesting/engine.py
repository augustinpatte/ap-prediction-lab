"""Event-driven portfolio simulator: cash, locked capital, settlement, exposure limits.

Events are processed in time order. A position's payout becomes cash only at the market's
resolution time. Positions are held to settlement. Open positions are carried at cost, so the
reported "stress drawdown" additionally marks all open positions to zero.
"""
from __future__ import annotations

import heapq
from dataclasses import dataclass, field

import numpy as np

from ..execution_simulation.fees import taker_fee
from ..execution_simulation.fills import OK, REASONS, BookStore, ExecParams, simulate_one


@dataclass(frozen=True)
class Signal:
    market_id: str
    cluster_id: str
    category: str
    t0_ms: int
    obs_idx: int
    direction: int          # +1 buy YES, -1 buy NO
    limit_price: float      # fixed at t0
    y: int                  # used ONLY at settlement
    resolved_ms: int
    fee_rate: float


@dataclass(frozen=True)
class RiskLimits:
    initial_capital: float
    stake_fraction: float = 0.02
    min_stake_usd: float = 1.0
    max_stake_usd: float = 200.0
    max_cluster_exposure_fraction: float = 0.10
    max_total_exposure_fraction: float = 0.80
    max_market_positions: int = 1


@dataclass
class PortfolioResult:
    equity_t: list = field(default_factory=list)
    equity: list = field(default_factory=list)
    cash: list = field(default_factory=list)
    exposure: list = field(default_factory=list)
    trades: list = field(default_factory=list)
    rejects: dict = field(default_factory=dict)
    initial_capital: float = 0.0
    final_equity: float = 0.0


def settle_value(shares: float, direction: int, y: int) -> float:
    """YES tokens pay 1 if y == 1; NO tokens pay 1 if y == 0."""
    if direction not in (1, -1) or y not in (0, 1):
        raise ValueError("invalid settlement inputs")
    return shares if (y == 1) == (direction == 1) else 0.0


def max_drawdown(equity) -> tuple[float, float]:
    """(absolute, fraction of running peak)."""
    e = np.asarray(equity, dtype=float)
    if e.size == 0:
        return 0.0, 0.0
    peak = np.maximum.accumulate(e)
    dd = peak - e
    return float(dd.max()), float(np.max(np.where(peak > 0, dd / np.maximum(peak, 1e-12), 0.0)))


def run_portfolio(signals: list[Signal], store: BookStore, execp: ExecParams, risk: RiskLimits,
                  fee_multiplier: float = 1.0) -> PortfolioResult:
    res = PortfolioResult(initial_capital=risk.initial_capital)
    cash = risk.initial_capital
    open_heap: list = []  # (resolved_ms, seq, position)
    exposure = 0.0
    by_cluster: dict[str, float] = {}
    by_market: dict[str, int] = {}
    seq = 0

    def record(t: int, stress: bool = False) -> None:
        res.equity_t.append(t)
        res.cash.append(cash)
        res.exposure.append(exposure)
        res.equity.append(cash + exposure)

    def reject(reason: str) -> None:
        res.rejects[reason] = res.rejects.get(reason, 0) + 1

    def settle_until(t: float) -> None:
        nonlocal cash, exposure
        while open_heap and open_heap[0][0] <= t:
            when, _, pos = heapq.heappop(open_heap)
            payout = settle_value(pos["shares"], pos["direction"], pos["y"])
            cash += payout
            exposure -= pos["outlay"]
            by_cluster[pos["cluster_id"]] -= pos["outlay"]
            by_market[pos["market_id"]] -= 1
            pos["payout"] = payout
            pos["pnl"] = payout - pos["outlay"]
            pos["exit_ms"] = when
            record(when)

    lat = int(round(execp.latency_seconds * 1000))
    ordered = sorted(signals, key=lambda s: (s.t0_ms + lat, s.market_id, s.t0_ms))
    if ordered:
        record(ordered[0].t0_ms)

    def fill_time(s: Signal) -> float:
        t = store.m[s.market_id]["t"]
        return t[s.obs_idx] if 0 <= s.obs_idx < len(t) else float("inf")

    for s in sorted(ordered, key=lambda s: (fill_time(s), s.market_id, s.t0_ms)):
        when = fill_time(s)
        if when == float("inf"):
            reject("no_book_in_time")
            continue
        settle_until(when)
        if when >= s.resolved_ms:
            reject("market_already_resolved")
            continue
        if by_market.get(s.market_id, 0) >= risk.max_market_positions:
            reject("market_position_limit")
            continue
        stake = min(risk.initial_capital * risk.stake_fraction, risk.max_stake_usd)
        stake = max(stake, risk.min_stake_usd)
        room = min(
            risk.max_total_exposure_fraction * risk.initial_capital - exposure,
            risk.max_cluster_exposure_fraction * risk.initial_capital - by_cluster.get(s.cluster_id, 0.0),
            cash,
        )
        if room < risk.min_stake_usd:
            reject("exposure_or_cash_limit")
            continue
        stake = min(stake, room)
        # keep room for the fee so that cash can never go negative
        stake = stake / (1.0 + s.fee_rate * fee_multiplier)
        status, shares, cost = simulate_one(store, s.market_id, s.obs_idx, s.t0_ms + lat, s.direction,
                                            s.limit_price, execp, stake_usd=stake)
        if status != OK:
            reject(REASONS[status])
            continue
        fee = taker_fee(shares, cost / shares, s.fee_rate, fee_multiplier)
        outlay = cost + fee
        cash -= outlay
        exposure += outlay
        by_cluster[s.cluster_id] = by_cluster.get(s.cluster_id, 0.0) + outlay
        by_market[s.market_id] = by_market.get(s.market_id, 0) + 1
        pos = {"market_id": s.market_id, "cluster_id": s.cluster_id, "category": s.category,
               "entry_ms": int(when), "direction": s.direction, "shares": shares, "cost": cost, "fee": fee,
               "outlay": outlay, "y": s.y, "requested_stake": stake, "partial": cost < stake * 0.999}
        res.trades.append(pos)
        seq += 1
        heapq.heappush(open_heap, (s.resolved_ms, seq, pos))
        record(int(when))
    settle_until(float("inf"))
    res.final_equity = cash
    return res


def portfolio_metrics(res: PortfolioResult) -> dict:
    tr = res.trades
    pnl = np.array([t["pnl"] for t in tr]) if tr else np.array([])
    outlay = float(sum(t["outlay"] for t in tr))
    fees = float(sum(t["fee"] for t in tr))
    net = res.final_equity - res.initial_capital
    dd_abs, dd_frac = max_drawdown(res.equity)
    stress_abs, stress_frac = max_drawdown(res.cash)  # open positions marked to zero
    peak_exposure = max(res.exposure, default=0.0)
    avg_exposure = 0.0
    span_days = 0.0
    if len(res.equity_t) > 1:
        dt = np.diff(np.asarray(res.equity_t, dtype=float))
        total = dt.sum()
        if total > 0:
            avg_exposure = float(np.dot(np.asarray(res.exposure[:-1]), dt) / total)
            span_days = total / 86_400_000
    gains, losses = float(pnl[pnl > 0].sum()), float(-pnl[pnl < 0].sum())
    cluster_pnl: dict[str, float] = {}
    for t in tr:
        cluster_pnl[t["cluster_id"]] = cluster_pnl.get(t["cluster_id"], 0.0) + t["pnl"]
    ranked = sorted(cluster_pnl.values(), reverse=True)
    return {
        "initial_capital": res.initial_capital, "n_trades": len(tr),
        "gross_pnl_before_fees": net + fees, "fees": fees, "net_pnl": net,
        "return_on_initial": net / res.initial_capital,
        "turnover_usd": outlay, "return_on_turnover": net / outlay if outlay else 0.0,
        "peak_exposure": peak_exposure, "avg_exposure": avg_exposure,
        "return_on_peak_deployed": net / peak_exposure if peak_exposure else 0.0,
        "capital_utilization": avg_exposure / res.initial_capital, "span_days": span_days,
        "net_pnl_per_day": net / span_days if span_days else 0.0,
        "max_drawdown_usd": dd_abs, "max_drawdown_frac": dd_frac,
        "stress_drawdown_usd": stress_abs, "stress_drawdown_frac": stress_frac,
        "profit_factor": gains / losses if losses else None,
        "mean_trade_pnl": float(pnl.mean()) if pnl.size else 0.0,
        "median_trade_pnl": float(np.median(pnl)) if pnl.size else 0.0,
        "win_rate": float((pnl > 0).mean()) if pnl.size else 0.0,
        "partial_fills": int(sum(t["partial"] for t in tr)),
        "clusters_traded": len(cluster_pnl),
        "pnl_without_top1_cluster": net - sum(ranked[:1]),
        "pnl_without_top5_clusters": net - sum(ranked[:5]),
        "rejects": dict(res.rejects),
    }
