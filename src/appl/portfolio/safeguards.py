"""Configurable simulated portfolio safeguards, evaluated by controlled comparison (family S in the report).

Every safeguard is a refusal rule. The engine supports a NO-POSITION outcome whenever evidence is
insufficient. Safeguards are not assumed to help: each is added alone, then all together, on IDENTICAL signal
streams, and the change in P&L, drawdown, worst day and utilisation is reported with a bootstrap over events.
No Martingale, no loss-recovery escalation, no leverage (stake never exceeds the configured fraction of
INITIAL capital and never exceeds cash).

Signal record (all fields point-in-time):
  event, cat, entry_t, close_t, cost_per_share (c0), pnl_per_share (hold-to-resolution result),
  age_s (quote freshness), missing_feature (bool), activity (turnover proxy or None), corr_group (str)
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np


@dataclass
class Limits:
    capital: float = 1000.0
    stake_fraction: float = 0.01
    max_event_exposure: float | None = None        # fraction of capital
    max_corr_exposure: float | None = None
    max_category_exposure: float | None = None
    max_drawdown_halt: float | None = None         # stop opening positions once drawdown from peak exceeds this
    max_quote_age_s: float | None = None
    require_complete_features: bool = False
    min_activity: float | None = None              # liquidity constraint proxy
    max_cost_uncertainty: float | None = None      # reject if the fee rate ambiguity exceeds this (not used on E1)
    data_outage: tuple | None = None               # (start_t, end_t) window with no data: signals inside are refused


def run(signals: list[dict], lim: Limits) -> dict:
    sig = sorted(signals, key=lambda s: s["entry_t"])
    stake = lim.capital * lim.stake_fraction
    cash, realised = lim.capital, 0.0
    open_pos: list[dict] = []
    refused: dict[str, int] = {}
    equity_events = []                            # (time, realised pnl after close)
    peak = lim.capital
    taken = 0
    util = []

    def close_until(t):
        nonlocal cash, realised, peak
        still = []
        for p in sorted(open_pos, key=lambda p: p["close_t"]):
            if p["close_t"] <= t:
                cash += p["cost"] + p["pnl"]
                realised += p["pnl"]
                equity_events.append((p["close_t"], p["pnl"]))
                peak = max(peak, lim.capital + realised)
            else:
                still.append(p)
        open_pos[:] = still

    def refuse(why):
        refused[why] = refused.get(why, 0) + 1

    for s in sig:
        close_until(s["entry_t"])
        exp = lambda key, val: sum(p["cost"] for p in open_pos if p[key] == val)
        if lim.data_outage and lim.data_outage[0] <= s["entry_t"] < lim.data_outage[1]:
            refuse("data_outage"); continue
        if lim.max_quote_age_s is not None and s["age_s"] > lim.max_quote_age_s:
            refuse("stale_quote"); continue
        if lim.require_complete_features and s["missing_feature"]:
            refuse("missing_features"); continue
        if lim.min_activity is not None and (s["activity"] is None or s["activity"] < lim.min_activity):
            refuse("thin_activity"); continue
        if lim.max_drawdown_halt is not None and (peak - (lim.capital + realised)) / lim.capital > lim.max_drawdown_halt:
            refuse("drawdown_halt"); continue
        cost = min(stake, cash)
        if cost < 0.5 * stake:
            refuse("no_cash"); continue
        if lim.max_event_exposure is not None and exp("event", s["event"]) + cost > lim.max_event_exposure * lim.capital:
            refuse("event_limit"); continue
        if lim.max_category_exposure is not None and exp("cat", s["cat"]) + cost > lim.max_category_exposure * lim.capital:
            refuse("category_limit"); continue
        if lim.max_corr_exposure is not None and exp("corr_group", s["corr_group"]) + cost > lim.max_corr_exposure * lim.capital:
            refuse("correlated_limit"); continue
        shares = cost / s["cost_per_share"]
        cash -= cost
        open_pos.append({"event": s["event"], "cat": s["cat"], "corr_group": s["corr_group"], "close_t": s["close_t"],
                         "cost": cost, "pnl": shares * s["pnl_per_share"]})
        taken += 1
        util.append(1 - cash / lim.capital)
    close_until(float("inf"))
    eq = np.cumsum([p for _, p in sorted(equity_events)]) if equity_events else np.array([0.0])
    pk = np.maximum.accumulate(np.concatenate([[0.0], eq]))
    dd = float(np.max(pk[1:] - eq)) if len(eq) else 0.0
    days = {}
    for t, p in equity_events:
        days[int(t // 86400)] = days.get(int(t // 86400), 0.0) + p
    return {"pnl": float(realised), "max_drawdown": dd, "worst_day": float(min(days.values())) if days else 0.0,
            "positions": taken, "refused": refused, "mean_utilisation": float(np.mean(util)) if util else 0.0,
            "return_on_capital": float(realised / lim.capital)}


def signals_from_positions(rows: list[dict], policy: str = "hold") -> list[dict]:
    out = []
    for r in rows:
        out.append({"event": r["event"], "cat": r["cat"], "entry_t": r["entry_t"], "close_t": r["close_t"],
                    "cost_per_share": r["res"]["_c0"], "pnl_per_share": r["res"][policy]["pnl"],
                    "age_s": r["age_s"], "missing_feature": r["missing_feature"], "activity": r["activity"],
                    "corr_group": f"{r['cat']}|{int(r['close_t'] // 86400)}"})
    return out


def compare(signals: list[dict], configs: dict[str, Limits], B: int = 200, seed: int = 0) -> dict:
    """Controlled comparison on identical signals. Bootstrap over EVENTS (all positions of an event together)."""
    base_name = "none"
    res = {n: run(signals, l) for n, l in configs.items()}
    events = sorted({s["event"] for s in signals})
    by = {e: [s for s in signals if s["event"] == e] for e in events}
    rng = np.random.default_rng(seed)
    d = {n: {"pnl": [], "max_drawdown": []} for n in configs if n != base_name}
    for _ in range(B):
        pick = rng.choice(len(events), len(events))
        sample = [dict(s, event=f"{events[i]}#{k}") for k, i in enumerate(pick) for s in by[events[i]]]
        b = run(sample, configs[base_name])
        for n in d:
            r = run(sample, configs[n])
            d[n]["pnl"].append(r["pnl"] - b["pnl"])
            d[n]["max_drawdown"].append(r["max_drawdown"] - b["max_drawdown"])
    for n in d:
        for m in ("pnl", "max_drawdown"):
            a = np.array(d[n][m])
            res[n][f"d_{m}_vs_none"] = {"est": res[n][m] - res[base_name][m], "lo": float(np.quantile(a, 0.025)),
                                        "hi": float(np.quantile(a, 0.975))}
    return res


STRESS = {
    "rare_adverse_outcome": lambda sig: [dict(s, pnl_per_share=-s["cost_per_share"]) if i % 25 == 0 else s for i, s in enumerate(sig)],
    "correlated_loss_one_category": lambda sig: [dict(s, pnl_per_share=-s["cost_per_share"]) if s["cat"] == "crypto" else s for s in sig],
    "price_gap_everywhere": lambda sig: [dict(s, pnl_per_share=s["pnl_per_share"] - 0.10) for s in sig],
}
