"""V3.1 portfolio accounting audit with hand-calculated synthetic positions (audit finding 12 and section 11).
Every expected number below is computed by hand in the comment next to it."""
import numpy as np
import pytest

from appl.portfolio.mtm import Ledger, Quote
from appl.position_management import policies as PM
from appl.execution_simulation.fees import taker_fee


def test_purchase_then_settlement_win_cash_and_pnl_reconcile_exactly():
    L = Ledger(1000.0)
    # 100 shares at 0.40 = 40 notional, fee 0.5 (given): cash 959.5, basis 40.5
    assert L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.5)
    assert L.cash == pytest.approx(959.5)
    pnl = L.settle(2, "p1", 1.0)                       # payout 100: pnl 100 - 40.5 = 59.5
    assert pnl == pytest.approx(59.5) and L.cash == pytest.approx(1059.5) and L.realized == pytest.approx(59.5)
    inv = L.invariants()
    assert inv["cash_identity_error"] < 1e-9 and inv["per_position_vs_aggregate_error"] < 1e-9 and inv["n_open"] == 0


def test_settlement_loss():
    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.5)
    assert L.settle(2, "p1", 0.0) == pytest.approx(-40.5) and L.cash == pytest.approx(959.5)
    assert L.invariants()["cash_identity_error"] < 1e-9


def test_partial_liquidation_then_full_liquidation():
    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.5)                    # basis 40.5, 0.405 per share
    pnl1 = L.close(2, "p1", 30.0, proceeds_net=18.0)                # 30 shares: basis 12.15, proceeds 18, pnl 5.85
    assert pnl1 == pytest.approx(5.85) and L.pos["p1"].shares == pytest.approx(70.0) and L.pos["p1"].cost_basis == pytest.approx(28.35)
    assert L.invariants()["cash_identity_error"] < 1e-9               # holds with an open remainder
    pnl2 = L.close(3, "p1", 70.0, proceeds_net=21.0)                # remaining basis 28.35, proceeds 21, pnl -7.35
    assert pnl2 == pytest.approx(-7.35) and "p1" not in L.pos
    assert L.realized == pytest.approx(5.85 - 7.35) and L.cash == pytest.approx(959.5 + 18.0 + 21.0)
    inv = L.invariants()
    assert inv["cash_identity_error"] < 1e-9 and inv["per_position_vs_aggregate_error"] < 1e-9 and inv["n_closed_events"] == 2


def test_selling_more_than_held_is_clamped_to_the_position_not_created_from_nothing():
    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 10.0, 4.0, 0.0)
    L.close(2, "p1", 25.0, proceeds_net=5.0)                         # only 10 shares exist
    assert "p1" not in L.pos and L.cash == pytest.approx(996.0 + 5.0)


def test_complementary_positions_in_one_market_net_to_the_hand_calculated_pair_result():
    L = Ledger(1000.0)
    # buy 100 YES at 0.42 and 100 NO at 0.56: notional 42 + 56 = 98, fees 0.3 and 0.4 (given). One of them pays 100 whatever happens.
    L.open(1, "yes", "e1", "x", 100.0, 42.0, 0.3)
    L.open(1, "no", "e1", "x", 100.0, 56.0, 0.4)
    L.settle(2, "yes", 1.0)
    L.settle(2, "no", 0.0)
    assert L.realized == pytest.approx(100.0 - 98.0 - 0.7) and L.cash == pytest.approx(1000.0 + 1.3)
    assert L.invariants()["per_position_vs_aggregate_error"] < 1e-9


def test_cash_constraint_refuses_instead_of_borrowing():
    L = Ledger(50.0)
    assert L.open(1, "a", "e1", "x", 100.0, 40.0, 0.5)                  # cost 40.5, cash 9.5
    assert not L.open(1, "b", "e2", "x", 100.0, 40.0, 0.5) and L.refused_no_cash == 1 and L.cash == pytest.approx(9.5)


def test_position_identifier_collision_is_refused_not_overwritten():
    """V3 overwrote the open position silently: its shares and cost basis vanished from the books."""
    L = Ledger(1000.0)
    L.open(1, "p1", "e1", "x", 100.0, 40.0, 0.0)
    assert not L.open(2, "p1", "e1", "x", 50.0, 20.0, 0.0)
    assert L.pos["p1"].shares == 100.0 and L.cash == pytest.approx(960.0) and L.refused_duplicate_id == 1
    assert L.invariants()["cash_identity_error"] < 1e-9


def test_concurrent_exposure_and_utilization_on_the_mark():
    L = Ledger(1000.0)
    L.open(1, "a", "e1", "x", 100.0, 40.0, 0.0)
    L.open(1, "b", "e2", "x", 50.0, 30.0, 0.0)
    q = lambda pid, ts: Quote([0.5], [1e9], [0.52], [1e9])
    row = L.mark(5, q)
    assert row["n_positions"] == 2 and row["capital_exposed"] == pytest.approx(70.0) and row["cash"] == pytest.approx(930.0)


def test_executable_equity_walks_the_bid_ladder_and_values_missing_depth_at_zero():
    L = Ledger(0.0 + 1000.0, fee_rate=0.0)
    L.open(1, "a", "e1", "x", 100.0, 50.0, 0.0)
    row = L.mark(5, lambda pid, ts: Quote([0.50, 0.48], [30.0, 30.0], [0.52], [10.0]))       # only 60 of 100 shares have bids
    # liquidation value 30*0.50 + 30*0.48 = 29.4 ; cash 950 ; theoretical (mid 0.51): 100 * 0.51 = 51
    assert row["executable_equity"] == pytest.approx(950.0 + 29.4)
    assert row["theoretical_equity"] == pytest.approx(950.0 + 51.0)
    assert row["settled_equity"] == pytest.approx(1000.0)


def test_summary_labels_drawdown_as_a_sampled_lower_bound_and_carries_invariants():
    L = Ledger(1000.0)
    L.open(1, "a", "e1", "x", 100.0, 50.0, 0.0)
    L.mark(5, lambda pid, ts: Quote([0.50], [1e9], [0.52], [1e9]))
    s = L.summary()
    assert s["drawdown_basis"] == "grid_sampled_marks_lower_bound" and s["invariants"]["cash_identity_error"] < 1e-9


def test_fee_is_taken_once_on_the_taker_leg():
    assert taker_fee(100.0, 0.50, 0.05, 1.0) == pytest.approx(100 * 0.05 * 0.5 * 0.5)       # 1.25 by hand


# ---- management: a trigger is not an exit price (gap scenarios) ----------------------------------------------------------

def test_scratch_trigger_after_a_gap_fills_at_the_gapped_price_not_at_the_trigger():
    t = np.array([10.0, 20.0, 30.0, 40.0, 50.0])
    q = np.array([0.80, 0.78, 0.76, 0.30, 0.29])        # profitable path, then a gap down between t=30 and t=40
    c0 = 0.60
    out = PM.simulate_policies(t, q, c0, z=0.0, hs=0.01, rate=0.0, fee_mult=1.0, latency_s=0.0, a=0.25)
    m4 = out["M04"]
    # activation needs net_exit >= c0 + 0.25*(1-c0) = 0.70 (reached at 0.80 -0.01 = 0.79). Trigger: net_exit <= c0 = 0.60 first at q=0.30 (t=40).
    # The exit fills strictly after the trigger + latency, at t=50: net_exit = 0.29 - 0.01 = 0.28, far below the 0.60 'stop'.
    assert m4["traded"] and m4["exit_t"] == 50 and m4["exit_value"] == pytest.approx(0.28) and m4["pnl"] == pytest.approx(0.28 - 0.60)
    assert m4["broke_even"] is False and m4["gap"] == pytest.approx(0.01)


def test_trigger_on_the_last_observation_is_a_failed_exit_not_a_free_fill():
    t = np.array([10.0, 20.0, 30.0])
    q = np.array([0.80, 0.78, 0.40])                    # scratch triggers at the last path value: no later value exists
    out = PM.simulate_policies(t, q, 0.60, z=1.0, hs=0.01, rate=0.0, fee_mult=1.0, latency_s=0.0)
    assert out["M04"]["failed"] and not out["M04"]["traded"] and out["M04"]["pnl"] == pytest.approx(1.0 - 0.60)   # held to settlement


def test_each_policy_changes_only_its_own_result_and_hold_is_the_same_for_all():
    t = np.array([10.0, 20.0, 30.0, 40.0])
    q = np.array([0.70, 0.95, 0.95, 0.95])
    out = PM.simulate_policies(t, q, 0.60, z=1.0, hs=0.0, rate=0.0, fee_mult=1.0, latency_s=0.0)
    assert out["M01"]["pnl"] == pytest.approx(0.40) and not out["M01"]["traded"]
    assert out["M02"]["traded"] and out["M02"]["pnl"] == pytest.approx(0.95 - 0.60)          # exits at the first value after the trigger
    assert out["M03"]["pnl"] == pytest.approx(0.5 * (0.95 - 0.60) + 0.5 * 0.40)
