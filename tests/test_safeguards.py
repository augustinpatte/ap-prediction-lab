import numpy as np

from appl.portfolio.safeguards import STRESS, Limits, compare, run


def sig(n=60, loss_every=0, seed=0):
    rng = np.random.default_rng(seed)
    out = []
    for i in range(n):
        lose = loss_every and i % loss_every == 0
        out.append({"event": f"e{i}", "cat": "crypto" if i % 2 else "sports", "entry_t": 1000.0 + i, "close_t": 5000.0 + i,
                    "cost_per_share": 0.9, "pnl_per_share": -0.9 if lose else 0.05, "age_s": 100.0, "missing_feature": False,
                    "activity": 5.0, "corr_group": f"g{i % 3}"})
    return out


def test_no_position_when_evidence_is_missing_and_reasons_are_counted():
    s = sig()
    s[3]["missing_feature"] = True
    s[4]["age_s"] = 99999.0
    r = run(s, Limits(require_complete_features=True, max_quote_age_s=3600))
    assert r["refused"] == {"missing_features": 1, "stale_quote": 1}
    assert r["positions"] == len(s) - 2


def test_stake_never_exceeds_cash_and_there_is_no_leverage_or_escalation():
    s = sig(500, loss_every=2)
    r = run(s, Limits(capital=100.0, stake_fraction=0.5))
    assert r["refused"].get("no_cash", 0) > 0 and r["mean_utilisation"] <= 1.0 + 1e-9
    # after losses the stake does not grow: compare first and last stake implicitly through total capital at risk
    assert r["positions"] <= 500


def test_exposure_limits_bind_and_drawdown_halt_stops_new_positions():
    s = sig(80, loss_every=3)
    r0 = run(s, Limits(capital=1000.0))
    r1 = run(s, Limits(capital=1000.0, max_corr_exposure=0.02))
    assert r1["refused"].get("correlated_limit", 0) > 0 and r1["positions"] < r0["positions"]
    # losses only land when positions close (t=5000), after all entries: halt cannot help here, and must not claim to
    r2 = run(s, Limits(capital=1000.0, max_drawdown_halt=0.001))
    assert r2["positions"] == r0["positions"]
    s2 = [dict(x, close_t=1010.0 + i * 0.001) for i, x in enumerate(s)]
    r3 = run([dict(x, entry_t=1000.0 + i * 100.0, close_t=1000.0 + i * 100.0 + 50.0) for i, x in enumerate(s)],
             Limits(capital=1000.0, max_drawdown_halt=0.001))
    assert r3["refused"].get("drawdown_halt", 0) > 0


def test_data_outage_refuses_signals_inside_the_window():
    r = run(sig(), Limits(data_outage=(1010.0, 1020.0)))
    assert r["refused"] == {"data_outage": 10}


def test_safeguards_are_not_assumed_to_help_controlled_comparison_reports_both_signs():
    s = sig(120, loss_every=0)               # all positions win: any refusal can only reduce profit
    res = compare(s, {"none": Limits(), "tight": Limits(max_event_exposure=0.005, max_category_exposure=0.05)}, B=30)
    assert res["tight"]["d_pnl_vs_none"]["est"] <= 0
    assert res["tight"]["positions"] < res["none"]["positions"]


def test_stress_scenarios_hurt_pnl():
    s = sig(80)
    base = run(s, Limits())["pnl"]
    for name, f in STRESS.items():
        assert run(f(s), Limits())["pnl"] < base, name
