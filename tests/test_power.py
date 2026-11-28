import numpy as np
import pytest

from appl.v3 import power as W


def test_known_value_and_monotonicity():
    # sd 0.5, edge 0.1: ((1.96+0.8416)*5)^2 = 196.2
    assert W.n_required(0.5, 0.1) == pytest.approx(196.2, rel=0.01)
    assert W.n_required(0.5, 0.05) == pytest.approx(4 * W.n_required(0.5, 0.1))
    assert W.power_at(W.n_required(0.5, 0.1), 0.5, 0.1) == pytest.approx(0.80, abs=0.01)
    assert W.power_at(50, 0.5, 0.1) < W.power_at(500, 0.5, 0.1)
    assert W.power_at(1000, 0.5, 0.0) == pytest.approx(0.05, abs=0.001)           # no edge: size of the test


def test_event_sd_uses_event_means_not_trades():
    vals = [1, 1, 1, 1, 0, 0]
    ev = ["a", "a", "a", "a", "b", "b"]            # one heavy event must not look like four independent trades
    assert W.event_sd(vals, ev) == pytest.approx(np.std([1.0, 0.0], ddof=1))
    assert W.effective_events([1, 1, 1, 1, 1, 1], ev) == pytest.approx(36 / (16 + 4))


def test_training_and_retrospective_plans_are_labelled_and_can_disagree():
    """Audit finding 10: V3 certified power with the test sample's own (4 times smaller) SD."""
    from appl.v3 import power
    tr = power.training_based_plan(0.935, 216)
    re_ = power.retrospective_plan(0.217, 166)
    assert tr["basis"].startswith("training") and re_["basis"].startswith("test_sample") and "descriptive_only" in re_["basis"]
    assert tr["edge_0.03"]["events_needed_80pct_power"] > 15 * re_["edge_0.03"]["events_needed_80pct_power"]     # about 7,600 versus 411
    assert power.requirement_met(0.217, 166, 0.05) and not power.requirement_met(0.935, 166, 0.05)              # the verdict flips
