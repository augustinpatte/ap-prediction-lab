"""Mark-to-market and liquidation-value portfolio accounting (audit defect F).

V2 measured drawdown on SETTLED P&L only. A position bought at 0.60 that trades at 0.30 for two weeks and then
wins looks like zero drawdown there. Here equity is marked on a time grid with three valuations kept apart:

  executable_equity   cash + proceeds from walking the recorded BID ladder for the shares held, net of the taker
                      fee. Shares beyond displayed depth are valued at 0. Conservative, and the one used for the
                      maximum-drawdown claim.
  theoretical_equity  cash + shares * mid. A marked price is NOT an accessible exit price; this is context only.
  settled_equity      cash + realized P&L only (the V2 definition), kept for comparison.

If no quote exists at a grid time the last executable value is carried forward and the mark is flagged stale.
No leverage: opening a position needs cash. No position is ever assumed liquid without a recorded bid.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from ..execution_simulation.fees import taker_fee


@dataclass
class Quote:
    bid_px: list
    bid_sz: list
    ask_px: list = field(default_factory=list)
    ask_sz: list = field(default_factory=list)

    @property
    def mid(self):
        if self.bid_px and self.ask_px:
            return (max(self.bid_px) + min(self.ask_px)) / 2
        return None


@dataclass
class Position:
    pid: str
    event: str
    category: str
    shares: float
    cost_basis: float          # cash paid including fees, still attributable to the shares held
    open_ts: int
    last_exec_value: float = 0.0
    last_mid_value: float = 0.0


def liquidation_value(q: Quote | None, shares: float, fee_rate: float, fee_mult: float = 1.0) -> tuple[float, float]:
    """(net proceeds, shares actually liquidatable) from walking the recorded bids, best first."""
    if q is None or not q.bid_px or shares <= 0:
        return 0.0, 0.0
    order = np.argsort(-np.asarray(q.bid_px, float), kind="stable")
    left, proceeds, sold = shares, 0.0, 0.0
    for i in order:
        p, s = float(q.bid_px[i]), float(q.bid_sz[i])
        if p <= 0 or s <= 0:
            continue
        take = min(s, left)
        proceeds += take * p
        sold += take
        left -= take
        if left <= 1e-12:
            break
    if sold <= 0:
        return 0.0, 0.0
    avg = proceeds / sold
    return proceeds - taker_fee(sold, avg, fee_rate, fee_mult), sold


class Ledger:
    def __init__(self, capital: float, fee_rate: float = 0.05, fee_mult: float = 1.0):
        self.capital0 = float(capital)
        self.cash = float(capital)
        self.fee_rate, self.fee_mult = fee_rate, fee_mult
        self.pos: dict[str, Position] = {}
        self.realized = 0.0
        self.fees_paid = 0.0
        self.turnover = 0.0
        self.curve: list[dict] = []
        self.refused_no_cash = 0
        self.refused_duplicate_id = 0
        self.closed_pnl: list[dict] = []          # per-position realized P&L (partial closes and settlements), for reconciliation

    # -- events ---------------------------------------------------------------------------------------
    def open(self, ts, pid, event, category, shares, notional, fee) -> bool:
        if pid in self.pos:                   # V3.1: an identifier collision used to overwrite the open position silently
            self.refused_duplicate_id += 1
            return False
        cost = notional + fee
        if cost > self.cash + 1e-9:
            self.refused_no_cash += 1
            return False                      # no leverage, no borrowing
        self.cash -= cost
        self.fees_paid += fee
        self.turnover += notional
        self.pos[pid] = Position(pid, event, category, shares, cost, int(ts))
        return True

    def close(self, ts, pid, shares, proceeds_net, fee=0.0) -> float:
        """Sell `shares` of a position. proceeds_net already excludes the fee. Returns realized P&L."""
        p = self.pos[pid]
        shares = min(shares, p.shares)
        frac = shares / p.shares
        basis = p.cost_basis * frac
        pnl = proceeds_net - basis
        self.cash += proceeds_net
        self.realized += pnl
        self.fees_paid += fee
        self.turnover += proceeds_net
        self.closed_pnl.append({"pid": pid, "kind": "close", "shares": shares, "pnl": pnl})
        p.shares -= shares
        p.cost_basis -= basis
        if p.shares <= 1e-9:
            del self.pos[pid]
        return pnl

    def settle(self, ts, pid, payout_per_share) -> float:
        p = self.pos[pid]
        payout = p.shares * payout_per_share
        pnl = payout - p.cost_basis
        self.cash += payout
        self.realized += pnl
        self.closed_pnl.append({"pid": pid, "kind": "settle", "shares": p.shares, "pnl": pnl})
        del self.pos[pid]
        return pnl

    def invariants(self) -> dict:
        """Exact accounting identities, checked not assumed:
          cash + cost basis of open positions == initial capital + realized P&L          (cash and quantity flows reconcile)
          sum of per-position realized P&L      == aggregate realized P&L                  (no position is lost or counted twice)
        Errors are absolute dollars; both must be below 1e-9 in any consistent run."""
        open_basis = sum(p.cost_basis for p in self.pos.values())
        return {"cash_identity_error": abs(self.cash + open_basis - (self.capital0 + self.realized)),
                "per_position_vs_aggregate_error": abs(sum(x["pnl"] for x in self.closed_pnl) - self.realized),
                "n_closed_events": len(self.closed_pnl), "n_open": len(self.pos)}

    # -- valuation ------------------------------------------------------------------------------------
    def mark(self, ts, quote_fn) -> dict:
        """quote_fn(pid, ts) -> Quote | None, using ONLY data stamped at or before ts."""
        liq = mid = 0.0
        stale = 0
        for pid, p in self.pos.items():
            q = quote_fn(pid, ts)
            if q is None or not q.bid_px:
                stale += 1
                liq += p.last_exec_value
                mid += p.last_mid_value
                continue
            v, sold = liquidation_value(q, p.shares, self.fee_rate, self.fee_mult)
            p.last_exec_value = v
            m = q.mid if q.mid is not None else max(q.bid_px)
            p.last_mid_value = p.shares * m
            liq += v
            mid += p.last_mid_value
        invested = sum(p.cost_basis for p in self.pos.values())
        row = {"ts": int(ts), "cash": self.cash, "executable_equity": self.cash + liq, "theoretical_equity": self.cash + mid,
               "settled_equity": self.capital0 + self.realized, "n_positions": len(self.pos), "stale_marks": stale,
               "capital_exposed": invested}
        self.curve.append(row)
        return row

    # -- summary --------------------------------------------------------------------------------------
    def summary(self) -> dict:
        c = self.curve
        out = {"capital0": self.capital0, "realized_pnl": self.realized, "fees_paid": self.fees_paid,
               "turnover": self.turnover, "refused_no_cash": self.refused_no_cash, "refused_duplicate_id": self.refused_duplicate_id,
               "n_marks": len(c), "invariants": self.invariants(),
               # V3.1 labels. The quote function decides what 'executable' means: with the L2 simulator (portfolio_accounting/sim.py)
               # it is an ASSUMED bid of unlimited size, and equity is sampled on a coarse time grid, so drawdowns below are
               # grid-sampled LOWER BOUNDS on the true intra-grid maximum, not continuously observed maxima.
               "fees_paid_scope": "entry fees recorded here; exit fees are inside the net exit proceeds passed to close()",
               "drawdown_basis": "grid_sampled_marks_lower_bound"}
        if not c:
            return out
        for key in ("executable_equity", "theoretical_equity", "settled_equity"):
            e = np.array([r[key] for r in c], float)
            e = np.concatenate([[self.capital0], e])
            peak = np.maximum.accumulate(e)
            dd = peak - e
            out[f"max_drawdown_usd_{key}"] = float(dd.max())
            out[f"max_drawdown_frac_peak_{key}"] = float((dd / peak).max())
            out[f"max_drawdown_frac_initial_{key}"] = float(dd.max() / self.capital0)
        e = np.array([self.capital0] + [r["executable_equity"] for r in c])
        r = np.diff(e) / e[:-1]
        k = max(1, int(np.ceil(0.05 * len(r))))
        out["expected_shortfall_5pct_per_mark"] = float(np.sort(r)[:k].mean())
        out["final_executable_equity"] = float(e[-1])
        out["mean_capital_utilization"] = float(np.mean([x["capital_exposed"] / max(x["executable_equity"], 1e-9) for x in c]))
        out["stale_mark_share"] = float(sum(x["stale_marks"] for x in c) / max(1, sum(x["n_positions"] for x in c)))
        return out
