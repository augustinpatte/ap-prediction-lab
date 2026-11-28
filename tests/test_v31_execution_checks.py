"""V3.1 regression tests: execution timing rules and spread accounting (audit findings 3, 4 and 9).
All synthetic. None of these tests says anything about live data."""
import numpy as np
import polars as pl
import pytest

from appl.calibration.observations import Series
from appl.entry_models import decide as D
from appl.v31 import execution_checks as X
from appl.v3 import pipeline as P

from test_decide import COSTS, FakeStore, obs_row, trained


def test_fill_waiting_longer_than_max_wait_is_contradicted_not_accepted():
    # decision at 1000, latency 60: earliest 1060. An hourly grid value at 1060+3600 is a 3,600 s wait.
    status, why = X.check_fill_timing(1000, 60, 1060 + 3600, 10 ** 9)
    assert status == X.CONTRADICTED and any(w.startswith("fill_waited_3600s_over_max_300s") for w in why)


def test_fill_inside_the_wait_and_before_close_is_only_unverified_but_consistent():
    status, why = X.check_fill_timing(1000, 60, 1060 + 120, 5000)
    assert status == X.CONSISTENT and why == []          # never "verified": an L2 grid price is not an executable quote


def test_fill_at_or_after_market_close_is_contradicted():
    assert X.check_fill_timing(1000, 60, 2000, 2000)[0] == X.CONTRADICTED
    assert X.check_fill_timing(1000, 60, 2001, 2000)[0] == X.CONTRADICTED
    assert X.check_fill_timing(1000, 60, 1999, 2000, X.ExecRules(max_wait_s=5000))[0] == X.CONSISTENT


def test_unknown_close_time_cannot_establish_that_the_market_was_open():
    status, why = X.check_fill_timing(1000, 60, 1100, None)
    assert status == X.CONSISTENT and "close_time_unknown_so_open_state_unverified" in why


def test_fill_before_decision_plus_latency_is_contradicted():
    assert X.check_fill_timing(1000, 60, 1059, 5000)[0] == X.CONTRADICTED


def test_missing_fill_timestamp_is_no_price():
    assert X.check_fill_timing(1000, 60, None, 5000)[0] == X.NO_PRICE


def test_first_price_respects_max_wait_but_legacy_behaviour_is_preserved_when_none():
    hourly = {"m": None, "h": Series(np.array([0, 3600, 7200]), np.array([0.4, 0.5, 0.6])), "d": None}
    legacy = D.first_price_at_or_after(hourly, 100, 7200, max_wait_s=None)
    assert legacy == (0.5, 3600, "h")                    # V3 accepted a value 3,500 s after the intended entry
    assert D.first_price_at_or_after(hourly, 100, 7200, max_wait_s=300) is None
    assert D.first_price_at_or_after(hourly, 3500, 7200, max_wait_s=300) == (0.5, 3600, "h")


def test_decide_with_rules_rejects_a_slow_grid_fill_and_without_rules_reproduces_v3():
    b = trained(bias=0.9)
    # hourly grid only: first value at or after 1060 is at 4600 (3,540 s wait)
    st = FakeStore({"c1": {"d": None, "m": None, "h": Series(np.array([1000, 4600, 8200]), np.array([0.50, 0.50, 0.50]))}})
    # the covering rule for "h" needs t_exec >= E - COVER["h"]; use a scheduled end close enough
    row = obs_row("c1", 0.50, t=1000, E=5000)
    legacy = D.decide(pl.DataFrame([row]), b, st, COSTS, 60.0, legacy_v3=True)
    assert legacy["accepted"][0] and legacy["exec_verification"][0] == "not_checked"
    strict = D.decide(pl.DataFrame([row]), b, st, COSTS, 60.0, exec_rules=X.ExecRules(), closed_ts={"c1": 10 ** 6})
    assert not strict["accepted"][0] and strict["reason"][0].startswith("fill_contradicted:fill_waited")


def test_decide_with_rules_rejects_a_fill_after_market_close():
    b = trained(bias=0.9)
    st = FakeStore({"c1": {"d": None, "h": None, "m": Series(np.array([700, 1000, 1300, 1600]), np.array([0.5, 0.5, 0.5, 0.5]))}})
    ok = D.decide(pl.DataFrame([obs_row("c1", 0.5)]), b, st, COSTS, 60.0, exec_rules=X.ExecRules(), closed_ts={"c1": 5000})
    assert ok["accepted"][0] and ok["exec_verification"][0] == X.CONSISTENT
    closed = D.decide(pl.DataFrame([obs_row("c1", 0.5)]), b, st, COSTS, 60.0, exec_rules=X.ExecRules(), closed_ts={"c1": 1300})
    assert not closed["accepted"][0] and "fill_at_or_after_market_close" in closed["reason"][0]


# ---- spread accounting (hand-calculated) -------------------------------------------------------------------------------

def test_cost_decomposition_hand_example_without_clipping():
    d = X.decompose_cost(z=1.0, reference_price=0.60, half_spread=0.02, fee_rate=0.05)
    # ask 0.62, fee 0.05*0.62*0.38 = 0.01178, gross 0.40, spread 0.02, net 1 - 0.62 - 0.01178 = 0.36822
    assert d["ask"] == pytest.approx(0.62) and d["spread_paid"] == pytest.approx(0.02) and not d["clipped"]
    assert d["fee"] == pytest.approx(0.01178) and d["gross"] == pytest.approx(0.40) and d["net"] == pytest.approx(0.36822)
    assert d["identity_error"] < 1e-12


def test_clipped_ask_reports_the_spread_actually_paid_not_the_nominal_half_spread():
    # reference 0.97 + half spread 0.05 would be 1.02: clipped to 0.999. Spread paid is 0.029, not 0.05 (V3 reported 0.05).
    d = X.decompose_cost(z=1.0, reference_price=0.97, half_spread=0.05, fee_rate=0.05)
    assert d["clipped"] and d["ask"] == pytest.approx(0.999) and d["spread_paid"] == pytest.approx(0.029)
    assert d["gross"] == pytest.approx(0.03) and d["net"] == pytest.approx(1 - 0.999 - 0.05 * 0.999 * 0.001)
    assert d["identity_error"] < 1e-12


def test_reference_price_above_contract_bounds_is_flagged_and_gives_a_negative_spread():
    d = X.decompose_cost(z=1.0, reference_price=1.0, half_spread=0.05, fee_rate=0.05)
    assert d["reference_out_of_bounds"] and d["spread_paid"] < 0           # a purchase below its own reference: cannot be an executable cost


def test_economics_uses_the_spread_actually_paid_when_the_journal_has_it():
    base = {"accepted": True, "y": 1.0, "side": "A", "assumed_ask": 0.999, "half_spread_assumed": 0.05, "fee_rate": 0.05, "fee_mult": 1.0,
            "event_id": "e1", "market_id": "m1", "entry_reference_price": 0.97}
    e = P.economics(pl.DataFrame([base]))
    assert e["spread_cost"][0] == pytest.approx(0.029) and e["gross_pnl_per_share"][0] == pytest.approx(0.03)
    fee = e["fee_cost"][0]
    assert e["gross_pnl_per_share"][0] - e["spread_cost"][0] - fee == pytest.approx(e["net_pnl_per_share"][0])
    old = dict(base)
    del old["entry_reference_price"]
    e0 = P.economics(pl.DataFrame([old]))
    assert e0["net_pnl_per_share"][0] == pytest.approx(e["net_pnl_per_share"][0])    # net P&L is unchanged by the relabelling
