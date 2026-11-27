"""Dynamic position management, SIMULATED. Entry quality never enters the comparison: the identical set of
initial positions is run under every policy.

Prices are contract prices q in [0, 1] (the price of the side we hold). Costs are a HYPOTHETICAL
SENSITIVITY (half-spread plus the documented fee formula): neither dataset A nor B contains quotes.
A stop is never filled at its trigger price: the fill is the first path value strictly AFTER the trigger
time plus latency, so gaps are realised, and if no later value exists the position cannot be exited and is
held to resolution (counted as exit_failed).

Policies (per share of the initial position):
  hold                 no reaction. Also the 'no reaction to the observed signal' control.
  full_exit            sell everything at the post-trigger price
  half_exit            sell half, hold half
  hedge_full           buy the complementary contract for every share: payoff locked at 1 per pair
  hedge_half           hedge half the shares
  stop_loss            full exit with a WIDER fixed adverse move than the common trigger
  risk_cap             hold, but the initial stake is scaled so the worst-case loss fits a limit
Forbidden here and never implemented: martingale, loss-recovery escalation, leverage.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

POLICIES = ["hold", "full_exit", "half_exit", "hedge_full", "hedge_half", "stop_loss", "risk_cap"]


@dataclass
class Costs:
    half_spread: float = 0.01
    fee_rate: float = 0.05
    fee_mult: float = 1.0
    exit_spread_mult: float = 1.0        # stress: exits cost more than entries

    def fee(self, q):
        return self.fee_mult * self.fee_rate * q * (1 - q)


def first_trigger(t: np.ndarray, q: np.ndarray, i0: int, drop: float) -> int | None:
    """Index of the first path value after the entry whose contract price is at least `drop` below entry."""
    if i0 + 1 >= len(q):
        return None
    below = np.flatnonzero(q[i0 + 1:] <= q[i0] - drop)
    return int(i0 + 1 + below[0]) if below.size else None


def fill_index(t: np.ndarray, trig_t: float, latency_s: float) -> int | None:
    """First path index strictly after trigger time + latency."""
    j = int(np.searchsorted(t, trig_t + latency_s, side="right"))
    return j if j < len(t) else None


def simulate(t: np.ndarray, q: np.ndarray, i0: int, z: float, trigger_t: float | None, c: Costs,
             latency_s: float = 60.0, stop_drop: float = 0.20, risk_loss_cap_per_share: float = 0.5) -> dict:
    """One position, all policies. `z` is the contract outcome (1 if the held side wins). `trigger_t` is the
    time the management signal fired (None: never fired). Returns per-share P&L by policy plus bookkeeping."""
    q0 = float(q[i0])
    c0 = q0 + c.half_spread + c.fee(q0)             # entry cost per share
    hold = z - c0
    out = {p: {"pnl": hold, "extra_capital": 0.0, "traded": False} for p in POLICIES}
    out["_c0"] = c0
    # the common trigger path (full_exit, half_exit, hedge_*): signal at trigger_t
    j = fill_index(t, trigger_t, latency_s) if trigger_t is not None else None
    if trigger_t is not None and j is None:
        for p in ("full_exit", "half_exit", "hedge_full", "hedge_half"):
            out[p]["exit_failed"] = True
    if j is not None:
        qj = float(q[j])
        sell = qj - c.exit_spread_mult * c.half_spread - c.fee(qj)
        hedge_cost = (1 - qj) + c.exit_spread_mult * c.half_spread + c.fee(1 - qj)
        out["full_exit"].update(pnl=sell - c0, traded=True)
        out["half_exit"].update(pnl=0.5 * (sell - c0) + 0.5 * hold, traded=True)
        out["hedge_full"].update(pnl=1.0 - c0 - hedge_cost, traded=True, extra_capital=hedge_cost)
        out["hedge_half"].update(pnl=hold + 0.5 * ((1 - z) - hedge_cost), traded=True, extra_capital=0.5 * hedge_cost)
        out["_exit_price"] = qj
    # stop_loss: its own wider price trigger, evaluated on the path itself
    k = first_trigger(t, q, i0, stop_drop)
    if k is not None:
        js = fill_index(t, float(t[k]), latency_s)
        if js is None:
            out["stop_loss"]["exit_failed"] = True
        else:
            qs = float(q[js])
            out["stop_loss"].update(pnl=qs - c.exit_spread_mult * c.half_spread - c.fee(qs) - c0, traded=True)
            out["stop_loss"]["gap"] = float(q[k] - qs)      # how far the realised fill is below the level seen
    # risk_cap: scale shares so that the worst-case loss per position is at most risk_loss_cap_per_share
    scale = min(1.0, risk_loss_cap_per_share / c0)
    out["risk_cap"].update(pnl=hold * scale, scale=scale)
    return out


def max_drawdown(pnl_usd: np.ndarray, times: np.ndarray) -> float:
    """Largest peak-to-trough fall of the cumulative P&L when positions are ordered by close time.
    Positions are treated sequentially (no concurrency model), so this is a lower bound on a real drawdown."""
    if len(pnl_usd) == 0:
        return 0.0
    eq = np.cumsum(pnl_usd[np.argsort(times, kind="stable")])
    peak = np.maximum.accumulate(np.concatenate([[0.0], eq]))
    return float(np.max(peak[1:] - eq))


def expected_shortfall(x: np.ndarray, alpha: float = 0.05) -> float:
    if len(x) == 0:
        return float("nan")
    k = max(1, int(np.ceil(alpha * len(x))))
    return float(np.sort(x)[:k].mean())
