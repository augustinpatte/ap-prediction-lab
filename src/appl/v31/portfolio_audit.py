"""Synthetic portfolio-accounting audit: runs hand-calculated scenarios through the real ledger and reports expected versus actual.
The same scenarios are asserted in tests/test_v31_portfolio_accounting.py; this module exists so that the audit file is GENERATED
by code from the implementation, not typed."""
from __future__ import annotations

import numpy as np

from ..portfolio.mtm import Ledger, Quote
from ..position_management import policies as PM


def run() -> dict:
    rows = []

    def check(name, expected, actual, note=""):
        rows.append({"scenario": name, "expected_by_hand": expected, "actual": actual, "abs_error": abs(expected - actual), "note": note})

    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.5)
    check("purchase: cash after 100 shares at 0.40 + 0.50 fee", 959.5, L.cash)
    check("settlement win: realized = 100 - 40.5", 59.5, L.settle(2, "p1", 1.0))
    inv = L.invariants()
    check("cash identity after win", 0.0, inv["cash_identity_error"])
    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.5)
    check("partial liquidation 30 shares for 18.0: realized", 5.85, L.close(2, "p1", 30.0, 18.0))
    check("remaining cost basis", 28.35, L.pos["p1"].cost_basis)
    check("full liquidation of remainder for 21.0: realized", -7.35, L.close(3, "p1", 70.0, 21.0))
    inv = L.invariants()
    check("per-position vs aggregate realized P&L", 0.0, inv["per_position_vs_aggregate_error"])
    L = Ledger(1000.0)
    L.open(1, "yes", "e1", "x", 100.0, 42.0, 0.3)
    L.open(1, "no", "e1", "x", 100.0, 56.0, 0.4)
    L.settle(2, "yes", 1.0)
    L.settle(2, "no", 0.0)
    check("complementary pair: realized = 100 - 98 - 0.7", 1.3, L.realized)
    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.0)
    ok = L.open(2, "p1", "e1", "x", 50.0, 20.0, 0.0)
    check("identifier collision refused (0 = refused)", 0.0, float(ok), "V3 overwrote the open position silently")
    L = Ledger(1000.0, fee_rate=0.0)
    L.open(1, "a", "e1", "x", 100.0, 50.0, 0.0)
    row = L.mark(5, lambda pid, ts: Quote([0.50, 0.48], [30.0, 30.0], [0.52], [10.0]))
    check("executable equity when only 60 of 100 shares have bids", 950.0 + 29.4, row["executable_equity"], "shares beyond displayed depth are worth 0")
    t = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
    q = np.array([0.80, 0.78, 0.76, 0.30, 0.29])
    m4 = PM.simulate_policies(t, q, 0.60, z=0.0, hs=0.01, rate=0.0, fee_mult=1.0, latency_s=0.0)["M04"]
    check("gap scenario: scratch trigger fills at the gapped price (net exit 0.28), not at the stop", 0.28 - 0.60, m4["pnl"], "a trigger is not an exit price")
    t2, q2 = np.array([10.0, 20.0, 30.0]), np.array([0.80, 0.78, 0.40])
    m4b = PM.simulate_policies(t2, q2, 0.60, z=1.0, hs=0.01, rate=0.0, fee_mult=1.0, latency_s=0.0)["M04"]
    check("trigger on the last observation: exit FAILS and the position is held (0 = no exit traded)", 0.0, float(m4b["traded"]))
    worst = max(r["abs_error"] for r in rows)
    return {"scenarios": rows, "n": len(rows), "max_abs_error": worst, "all_below_1e-9": worst < 1e-9,
            "labels": {"depth": "ASSUMED_UNLIMITED in the L2 simulator (quote size 1e9)", "marks": "6-hourly grid: drawdown is a sampled lower bound",
                       "fees": "entry fees in fees_paid; exit fees inside net proceeds"}}
