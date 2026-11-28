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
    M = pl.DataFrame([{"market_id": "a", "horizon": "24h", "event_id": "ea", "policy": "M02", "traded": True, "exit_t": 3 * 86400, "exit_value": 0.70,
                       "pnl_per_share": 0.2}])
    hold = S.simulate(E, None, paths_for(rows, 0.5), capital=1000.0)
    exitd = S.simulate(E, M, paths_for(rows, 0.5), capital=1000.0, policy="M02")
    assert hold["realized_pnl"] == pytest.approx(-10.0) and exitd["realized_pnl"] == pytest.approx(20 * (0.70 - 0.50))


def test_two_positions_in_the_same_market_at_different_horizons_keep_separate_management_results():
    """Regression (found in the first A2 report): management rows were keyed by (market, event), so the horizons collided."""
    from appl.v3 import pipeline as P
    a, b = pos("m", 0.5, 0.0), pos("m", 0.5, 0.0)
    b["horizon"] = "6h"
    E = pl.DataFrame([a, b])
    M = pl.DataFrame([{"market_id": "m", "horizon": "24h", "event_id": "em", "policy": "M01", "pnl_per_share": -0.5, "cost_per_share": 0.5, "traded": False, "failed": False, "extra_capital": 0.0},
                      {"market_id": "m", "horizon": "6h", "event_id": "em", "policy": "M01", "pnl_per_share": -0.5, "cost_per_share": 0.5, "traded": False, "failed": False, "extra_capital": 0.0},
                      {"market_id": "m", "horizon": "24h", "event_id": "em", "policy": "M02", "pnl_per_share": 0.2, "cost_per_share": 0.5, "traded": True, "failed": False, "extra_capital": 0.0, "exit_t": 3 * 86400, "exit_value": 0.7},
                      {"market_id": "m", "horizon": "6h", "event_id": "em", "policy": "M02", "pnl_per_share": -0.5, "cost_per_share": 0.5, "traded": False, "failed": False, "extra_capital": 0.0}])
    summ = P.management_summary(M, B=50)
    assert summ["M02"]["n_positions"] == 2                                   # no cartesian duplication
    t = np.arange(0, 10 * 86400, 3600.0)
    paths = {"m|24h": (t, np.full(len(t), 0.5)), "m|6h": (t, np.full(len(t), 0.5))}
    out = S.simulate(E, M, paths, capital=1000.0, policy="M02")
    assert out["realized_pnl"] == pytest.approx(20 * 0.2 + 20 * -0.5)       # only the 24h position exited


def test_manage_output_feeds_the_portfolio_with_real_exit_values():
    """Regression: manage() rows lacked exit_value, so the portfolio booked every exit at $0 (found in the A2 report)."""
    from appl.calibration.observations import Series
    from appl.v3 import pipeline as P

    class Store:
        def get(self, cid):
            t = np.arange(0, 10 * 86400, 3600)
            p = np.where(t < 2 * 86400, 0.50, 0.80)                     # price jumps: profit target is reached
            return {"d": None, "h": None, "m": Series(t, p)}
    r = pos("a", 0.5, 0.0)
    r.update({"cost_per_share": 0.5, "_updates_json": "[]", "split": "x", "scheduled_end": 10 * 86400, "entry_grid_ts": 0})
    E = pl.DataFrame([r])
    M = P.manage(None, E, Store(), {}, 60.0)
    m02 = M.filter(pl.col("policy") == "M02").to_dicts()[0]
    assert m02["traded"] and m02["exit_value"] is not None and m02["exit_value"] > 0.7
    paths = S.build_paths(E, Store())
    out = S.simulate(E, M, paths, capital=1000.0, policy="M02")
    assert out["realized_pnl"] == pytest.approx(20 * (m02["exit_value"] - 0.5), rel=1e-6)
