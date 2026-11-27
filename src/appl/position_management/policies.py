"""Management of positions that a frozen entry model already selected (V3). Identical entries under every policy.

Contract-price path q_j of the HELD side after entry (q = A price for side A, 1 - A price for side B). Evidence L2: the
bid is ASSUMED to be q - half_spread, depth is unobserved, so an exit is always possible at the assumed bid
(`liquidity_unobserved` is reported). A trigger is never filled at its own price: the exit fills at the first path value
STRICTLY AFTER trigger time + latency; if none exists the position is held and counted as a failed exit.

    net_exit(q) = q - half_spread - fee(q)          (what one share nets when sold into the assumed bid)

Policies (parameters preregistered in amendment V3-A1; f = fraction of the way from entry cost c0 to payoff 1):
  M01 hold                      settle at the payoff
  M02 full profit exit          first j with net_exit(q_j) >= c0 + f (1 - c0), f = 0.50
  M03 partial profit exit       same trigger, sell half
  M04 scratch                   after net_exit has reached c0 + a (1 - c0) (a = 0.25) exit when it falls to c0
  M05 original edge gone        exit when the updated entry ceiling (p_hat' - k se') falls below c0
  M08 periodic reassessment     exit when updated p_hat_side < net_exit now (holding has no better expected value)
  M07 hedge (V2 simulator)      after an adverse move of 0.10 buy the complement for the whole position
M06 (opposite wallet) and M09 (liquidity) are not simulated here: they need wallet flow and book history.
"""
from __future__ import annotations

import numpy as np

from ..entry_models import pricing


def net_exit(q: float, hs: float, rate: float, fee_mult: float = 1.0) -> float:
    return q - hs - pricing.fee(q, rate, fee_mult)


def _first_after(t: np.ndarray, t_trig: float, latency_s: float):
    j = int(np.searchsorted(t, t_trig + latency_s, side="right"))
    return j if j < len(t) else None


def simulate_policies(t: np.ndarray, q: np.ndarray, c0: float, z: float, hs: float, rate: float, fee_mult: float,
                      latency_s: float, updates: list[dict] | None = None, f: float = 0.5, a: float = 0.25,
                      adverse: float = 0.10, k: float = 1.0) -> dict:
    """t, q: path strictly AFTER entry. `updates`: [{t, p_hat_side, se}] later model reassessments (frozen parameters).
    Returns per policy {pnl, traded, exit_t, exit_value, failed, reason}. pnl is per share, net of every cost."""
    hold = z - c0
    out = {m: {"pnl": hold, "traded": False, "failed": False, "exit_t": None, "reason": "held_to_settlement"} for m in
           ("M01", "M02", "M03", "M04", "M05", "M07", "M08")}
    if len(t) == 0:
        return out
    nx = np.array([net_exit(float(x), hs, rate, fee_mult) for x in q])

    def exit_at(trig_idx: int):
        j = _first_after(t, float(t[trig_idx]), latency_s)
        return j

    # M02 / M03: profit target
    target = c0 + f * (1 - c0)
    hit = np.flatnonzero(nx >= target)
    if hit.size:
        j = exit_at(int(hit[0]))
        if j is None:
            out["M02"].update(failed=True, reason="no_path_value_after_trigger")
            out["M03"].update(failed=True, reason="no_path_value_after_trigger")
        else:
            out["M02"].update(pnl=nx[j] - c0, traded=True, exit_t=int(t[j]), exit_value=float(nx[j]), reason="profit_target")
            out["M03"].update(pnl=0.5 * (nx[j] - c0) + 0.5 * hold, traded=True, exit_t=int(t[j]), exit_value=float(nx[j]),
                              reason="half_at_profit_target")
    # M04 scratch
    act = np.flatnonzero(nx >= c0 + a * (1 - c0))
    if act.size:
        after = np.flatnonzero(nx[act[0] + 1:] <= c0)
        if after.size:
            trig = int(act[0] + 1 + after[0])
            j = exit_at(trig)
            if j is None:
                out["M04"].update(failed=True, reason="no_path_value_after_trigger")
            else:
                out["M04"].update(pnl=nx[j] - c0, traded=True, exit_t=int(t[j]), exit_value=float(nx[j]),
                                  reason="scratch_trigger", gap=float(nx[trig] - nx[j]), broke_even=bool(nx[j] >= c0 - 1e-12))
    # M05 / M08: updated model estimates (frozen parameters)
    for u in (updates or []):
        if u["t"] <= t[0]:
            continue
        i = int(np.searchsorted(t, u["t"], side="right")) - 1
        if i < 0:
            continue
        ceil = pricing.price_ceiling(u["p_hat_side"], u["se"], k, rate, fee_mult)
        if not out["M05"]["traded"] and not out["M05"]["failed"] and (ceil is None or ceil < c0):
            j = exit_at(i)
            if j is None:
                out["M05"].update(failed=True, reason="no_path_value_after_trigger")
            else:
                out["M05"].update(pnl=nx[j] - c0, traded=True, exit_t=int(t[j]), exit_value=float(nx[j]), reason="entry_condition_no_longer_holds")
        if not out["M08"]["traded"] and not out["M08"]["failed"] and u["p_hat_side"] < nx[i]:
            j = exit_at(i)
            if j is None:
                out["M08"].update(failed=True, reason="no_path_value_after_trigger")
            else:
                out["M08"].update(pnl=nx[j] - c0, traded=True, exit_t=int(t[j]), exit_value=float(nx[j]), reason="hold_ev_below_sell_value")
    # M07 hedge after an adverse move (V2 trigger): buy the complement for every share
    q0 = c0  # entry cost is the reference for adverse move on the contract price
    adv = np.flatnonzero(q <= (c0 - hs - pricing.fee(c0, rate, fee_mult)) - adverse)
    if adv.size:
        j = exit_at(int(adv[0]))
        if j is None:
            out["M07"].update(failed=True, reason="no_path_value_after_trigger")
        else:
            hedge_cost = (1 - float(q[j])) + hs + pricing.fee(1 - float(q[j]), rate, fee_mult)
            out["M07"].update(pnl=1.0 - c0 - hedge_cost, traded=True, exit_t=int(t[j]), exit_value=float(hedge_cost),
                              reason="adverse_move_hedge", extra_capital=hedge_cost)
    return out
