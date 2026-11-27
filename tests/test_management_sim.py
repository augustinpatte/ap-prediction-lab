import numpy as np

from appl.management import sim
from appl.management.sim import Costs

C0 = Costs(half_spread=0.0, fee_rate=0.0)


def path(vals, step=3600):
    return np.arange(len(vals)) * float(step), np.array(vals, float)


def test_hold_and_hedge_full_lock_the_payoff_and_hand_arithmetic():
    t, q = path([0.80, 0.70, 0.40, 0.40])
    for z in (0.0, 1.0):
        r = sim.simulate(t, q, 0, z, trigger_t=t[1], c=C0, latency_s=60)
        assert abs(r["hold"]["pnl"] - (z - 0.80)) < 1e-12
        # trigger at t=3600, filled at the NEXT value (0.40): hedge costs 0.60, payoff locked at 1 - 0.80 - 0.60
        assert abs(r["hedge_full"]["pnl"] - (1 - 0.80 - 0.60)) < 1e-12
        assert abs(r["hedge_full"]["pnl"] - (z + (1 - z) - 0.80 - 0.60)) < 1e-12     # independent of the outcome
        assert abs(r["full_exit"]["pnl"] - (0.40 - 0.80)) < 1e-12
        assert abs(r["half_exit"]["pnl"] - (0.5 * (0.40 - 0.80) + 0.5 * (z - 0.80))) < 1e-12
        assert abs(r["hedge_half"]["pnl"] - (z - 0.80 + 0.5 * ((1 - z) - 0.60))) < 1e-12


def test_a_stop_is_never_filled_at_its_trigger_level_a_gap_is_realised():
    t, q = path([0.80, 0.55, 0.20, 0.20])          # falls 0.25 in one step: stop level 0.60 is jumped over
    r = sim.simulate(t, q, 0, 0.0, None, C0, latency_s=60, stop_drop=0.20)
    assert r["stop_loss"]["traded"] and abs(r["stop_loss"]["pnl"] - (0.20 - 0.80)) < 1e-12   # filled at 0.20, not 0.60
    assert r["stop_loss"]["gap"] > 0.3


def test_exit_impossible_when_no_later_price_exists_position_is_held_and_flagged():
    t, q = path([0.80, 0.30])
    r = sim.simulate(t, q, 0, 1.0, trigger_t=t[1], c=C0, latency_s=60)
    assert r["full_exit"].get("exit_failed") and r["full_exit"]["pnl"] == r["hold"]["pnl"]
    assert not r["full_exit"]["traded"]


def test_costs_make_exits_and_hedges_worse_and_stress_multiplier_bites():
    t, q = path([0.80, 0.60, 0.60, 0.60])
    a = sim.simulate(t, q, 0, 1.0, t[1], Costs(0.01, 0.05, 1.0, 1.0))
    b = sim.simulate(t, q, 0, 1.0, t[1], Costs(0.01, 0.05, 1.0, 4.0))
    assert b["full_exit"]["pnl"] < a["full_exit"]["pnl"] < sim.simulate(t, q, 0, 1.0, t[1], C0)["full_exit"]["pnl"]
    assert b["hedge_full"]["pnl"] < a["hedge_full"]["pnl"]


def test_risk_cap_never_increases_the_loss_and_never_adds_leverage():
    t, q = path([0.90, 0.9])
    r = sim.simulate(t, q, 0, 0.0, None, C0, risk_loss_cap_per_share=0.5)
    assert r["risk_cap"]["scale"] <= 1.0 and r["risk_cap"]["pnl"] >= r["hold"]["pnl"]
    r2 = sim.simulate(t, q, 0, 0.0, None, C0, risk_loss_cap_per_share=5.0)
    assert r2["risk_cap"]["scale"] == 1.0                       # a cap never scales UP (no leverage)


def test_drawdown_and_expected_shortfall_basics():
    assert sim.max_drawdown(np.array([1.0, -3.0, 1.0, -1.0]), np.arange(4)) == 3.0
    assert sim.max_drawdown(np.array([]), np.array([])) == 0.0
    assert sim.expected_shortfall(np.arange(100.0), 0.05) == np.arange(5).mean()


def test_no_policy_code_path_scales_up_or_escalates_after_losses():
    import inspect
    src = inspect.getsource(sim)
    code = "\n".join(l for l in src.splitlines() if not l.strip().startswith(("#", '"""')))
    assert "scale = min(1.0" in code
    for banned in ("martingale(", "double_down", "leverage="):
        assert banned not in code
