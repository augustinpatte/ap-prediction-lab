import numpy as np
import polars as pl
import pytest

from appl.portfolio_accounting import sim as S


def pos(mid, ask, z, entry=0, closed=10 * 86400, side="A", ev="e"):
    return {"market_id": mid, "horizon": "24h", "event_id": ev + mid, "category": "x", "assumed_ask": ask, "half_spread_assumed": 0.01,
            "fee_rate": 0.0, "fee_mult": 1.0, "entry_grid_ts": entry, "closed_ts": closed, "z": z, "scheduled_end": closed, "side": side}


def paths_for(rows, q):
    t = np.arange(0, 10 * 86400, 3600.0)
    return {r["market_id"] + "|" + r["horizon"]: (t, np.full(len(t), float(q))) for r in rows}


def test_below_minimum_order_size_is_refused_at_small_capital_and_taken_at_larger():
    rows = [pos("a", 0.5, 1.0)]
    E = pl.DataFrame(rows)
    small = S.simulate(E, None, paths_for(rows, 0.5), capital=100.0)          # 1% = $1 -> 2 shares < 5
    assert small["executed"] == 0 and small["refused"]["below_min_order_size"] == 1
    big = S.simulate(E, None, paths_for(rows, 0.5), capital=1000.0)           # $10 -> 20 shares
    assert big["executed"] == 1 and big["realized_pnl"] == pytest.approx(20 * (1.0 - 0.5))


def test_mark_to_market_drawdown_is_seen_while_settled_drawdown_is_zero():
    rows = [pos("a", 0.60, 1.0)]
    E = pl.DataFrame(rows)
    t = np.arange(0, 10 * 86400, 3600.0)
    q = np.where((t > 2 * 86400) & (t < 6 * 86400), 0.30, 0.60)                # collapses, recovers, then wins
    out = S.simulate(E, None, {"a|24h": (t, q)}, capital=1000.0)
    assert out["max_drawdown_usd_settled_equity"] == pytest.approx(0.0)
    assert out["max_drawdown_usd_executable_equity"] > 0.0
    assert out["realized_pnl"] > 0


def test_cash_limit_is_respected_with_many_concurrent_positions():
    rows = [pos(f"m{i}", 0.5, 1.0) for i in range(200)]
    E = pl.DataFrame(rows)
    out = S.simulate(E, None, paths_for(rows, 0.5), capital=500.0, stake_frac=0.05)     # $25 each, 200 positions = $5000 > cash
    assert out["executed"] < 200 and out["refused"]["no_cash"] > 0 and out["executed"] <= 20


def test_management_exit_changes_the_realized_result_on_the_same_position():
    rows = [pos("a", 0.5, 0.0)]
    E = pl.DataFrame(rows)
    M = pl.DataFrame([{"market_id": "a", "event_id": "ea", "policy": "M02", "traded": True, "exit_t": 3 * 86400, "exit_value": 0.70,
                       "pnl_per_share": 0.2}])
    hold = S.simulate(E, None, paths_for(rows, 0.5), capital=1000.0)
    exitd = S.simulate(E, M, paths_for(rows, 0.5), capital=1000.0, policy="M02")
    assert hold["realized_pnl"] == pytest.approx(-10.0) and exitd["realized_pnl"] == pytest.approx(20 * (0.70 - 0.50))
