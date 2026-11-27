import numpy as np
import pytest

from appl.position_management import policies as P

RATE = 0.0


def run(q, z=1.0, c0=0.50, hs=0.01, t=None, **kw):
    t = np.arange(len(q)) * 3600.0 if t is None else t
    return P.simulate_policies(t, np.array(q), c0, z, hs, RATE, 1.0, 60.0, **kw)


def test_hold_is_settlement_and_unreached_triggers_leave_identical_positions():
    r = run([0.50, 0.52, 0.51], z=1.0)
    assert r["M01"]["pnl"] == pytest.approx(0.5) and all(not v["traded"] for k, v in r.items() if k != "M01")


def test_profit_target_fills_after_trigger_not_at_trigger_price_and_gap_is_realized():
    # target = 0.5 + 0.5*0.5 = 0.75 net. q=0.77 -> net 0.76 triggers at idx1; fill is idx2 where price already fell
    r = run([0.60, 0.77, 0.70, 0.70], z=1.0)
    assert r["M02"]["traded"] and r["M02"]["exit_value"] == pytest.approx(0.70 - 0.01)
    assert r["M02"]["pnl"] == pytest.approx(0.69 - 0.50) and r["M02"]["pnl"] < 0.5          # gave up the win's upside
    assert r["M03"]["pnl"] == pytest.approx(0.5 * 0.19 + 0.5 * 0.5)


def test_exit_fails_when_no_later_path_value_exists_and_position_is_held():
    r = run([0.60, 0.80], z=0.0)                                   # trigger at the last point: nothing after it
    assert r["M02"]["failed"] and not r["M02"]["traded"] and r["M02"]["pnl"] == pytest.approx(-0.5)


def test_scratch_activates_then_exits_near_entry_and_reports_gap_failures():
    # activation net >= 0.5+0.25*0.5 = 0.625 -> q>=0.635; then price collapses through c0 in one step (gap)
    r = run([0.55, 0.65, 0.40, 0.30], z=0.0)
    assert r["M04"]["traded"] and r["M04"]["reason"] == "scratch_trigger"
    assert r["M04"]["pnl"] == pytest.approx(0.30 - 0.01 - 0.50)    # filled after the gap: NOT break-even
    assert r["M04"]["broke_even"] is False and r["M04"]["gap"] > 0


def test_scratch_never_activates_without_the_prior_appreciation():
    r = run([0.55, 0.50, 0.30, 0.20], z=0.0)
    assert not r["M04"]["traded"] and r["M04"]["pnl"] == pytest.approx(-0.5)


def test_model_reassessment_exits_when_the_original_edge_is_gone_or_hold_ev_is_below_sale_value():
    t = np.arange(4) * 3600.0
    upd = [{"t": 3600.0, "p_hat_side": 0.30, "se": 0.02}]          # model now thinks the side is worth 0.30
    r = run([0.60, 0.60, 0.60, 0.60], z=1.0, t=t, updates=upd)
    assert r["M05"]["traded"] and r["M08"]["traded"]
    assert r["M05"]["reason"] == "entry_condition_no_longer_holds"
    keep = run([0.60] * 4, z=1.0, t=t, updates=[{"t": 3600.0, "p_hat_side": 0.9, "se": 0.01}])
    assert not keep["M05"]["traded"] and not keep["M08"]["traded"]


def test_hedge_costs_extra_capital_and_locks_a_payoff():
    r = run([0.45, 0.30, 0.25, 0.20], z=1.0, c0=0.52)
    assert r["M07"]["traded"] and r["M07"]["extra_capital"] > 0
    # payoff of hedged position is 1 - c0 - hedge cost regardless of outcome: same for z=0
    r0 = run([0.45, 0.30, 0.25, 0.20], z=0.0, c0=0.52)
    assert r["M07"]["pnl"] == pytest.approx(r0["M07"]["pnl"])
