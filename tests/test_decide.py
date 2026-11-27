import numpy as np
import polars as pl

from appl.calibration.observations import Series
from appl.entry_models import decide as D
from appl.entry_models import em1


class FakeStore:
    def __init__(self, series):
        self.s = series

    def get(self, cid):
        return self.s[cid]


COSTS = {"base_half_spread": 0.01, "fee_rate_by_category": {"x": 0.05, "other": 0.05}}


def obs_row(cid, p, t=1000, E=100000):
    return {"cid": cid, "event_id": "e" + cid, "category": "x", "split": "validation", "calib": True, "horizon": "24h", "t": t,
            "E": E, "p": p, "age_s": 60.0, "price_kind": "m", "market_age_days": 10.0, "month": "2026-07", "vol_72h": 0.1,
            "actfrac_72h": 0.3}


def trained(bias):
    rng = np.random.default_rng(0)
    n = 3000
    p = rng.uniform(0.05, 0.95, n)
    y = (rng.random(n) < 1 / (1 + np.exp(-(np.log(p / (1 - p)) + bias)))).astype(float)
    d = pl.DataFrame({"p": p, "y": y, "category": "x", "event_id": [f"t{i}" for i in range(n)], "horizon": "24h",
                      "vol_72h": 0.1, "actfrac_72h": 0.3})
    b = em1.Bundle().fit(d, lambda x: np.ones(x.height))
    return b


def store_for(cid, q_after, t_after=1000 + 5):
    # five-minute grid: a value at t=1000 and the first value at or after t+latency
    return FakeStore({cid: {"d": None, "h": None, "m": Series(np.array([700, 1000, 1300, 1600]), np.array([0.50, 0.50, q_after, q_after]))}})


def test_entry_uses_the_first_price_at_or_after_decision_plus_latency_never_an_earlier_one():
    got = D.first_price_at_or_after({"m": Series(np.array([700, 1000, 1300]), np.array([0.4, 0.5, 0.6]))}, 1005, 100000 - 10)
    assert got[0] == 0.6 and got[1] == 1300
    assert D.first_price_at_or_after({"m": Series(np.array([700, 1000]), np.array([0.4, 0.5]))}, 1005, 1100) is None


def test_biased_world_accepts_the_underpriced_side_and_a_moved_price_is_rejected_not_filled_at_the_old_price():
    b = trained(bias=0.9)                         # model believes outcomes are much likelier than the price says
    cheap = D.decide(pl.DataFrame([obs_row("c1", 0.50)]), b, store_for("c1", 0.50), COSTS, 60.0)
    assert cheap["accepted"][0] and cheap["side"][0] == "A" and cheap["reason"][0] == "ask_at_or_below_ceiling"
    moved = D.decide(pl.DataFrame([obs_row("c2", 0.50)]), b, store_for("c2", 0.90), COSTS, 60.0)   # price ran away
    assert not moved["accepted"][0] and moved["reason"][0] == "assumed_ask_above_ceiling"


def test_calibrated_model_refuses_almost_everything_when_costs_are_positive():
    b = trained(bias=0.0)
    rows = [obs_row(f"c{i}", p) for i, p in enumerate(np.linspace(0.1, 0.9, 30))]
    st = FakeStore({f"c{i}": store_for(f"c{i}", p).get(f"c{i}") for i, p in enumerate(np.linspace(0.1, 0.9, 30))})
    j = D.decide(pl.DataFrame(rows), b, st, COSTS, 60.0)
    assert j["accepted"].sum() == 0


def test_journal_carries_the_audit_fields_and_the_evidence_level():
    b = trained(0.9)
    j = D.decide(pl.DataFrame([obs_row("c1", 0.5)]), b, store_for("c1", 0.5), COSTS, 60.0)
    for col in ("model_version", "event_id", "market_id", "signal_ts", "information_available_ts", "features", "p_hat", "se",
                "ceiling_chosen_side", "assumed_ask", "ev_at_assumed_ask", "reason", "evidence_level", "available_qty",
                "earliest_exec_ts"):
        assert col in j.columns, col
    assert j["evidence_level"][0].startswith("L2") and j["available_qty"][0] is None
    assert j["earliest_exec_ts"][0] == 1060 and j["information_available_ts"][0] == 940


def test_horizon_without_a_model_and_out_of_range_inputs_are_rejected_with_a_reason():
    b = trained(0.9)
    r = obs_row("c1", 0.5)
    r["horizon"] = "7d"
    assert D.decide(pl.DataFrame([r]), b, store_for("c1", 0.5), COSTS, 60.0)["reason"][0] == "no_model_for_horizon"
    assert D.decide(pl.DataFrame([obs_row("c1", 0.995)]), b, store_for("c1", 0.5), COSTS, 60.0)["reason"][0] == "input_outside_valid_range"
