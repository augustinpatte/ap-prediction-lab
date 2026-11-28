"""Regression tests for the V3 repairs of audit defects A, B, C and E."""
import numpy as np
import polars as pl

from appl.v3 import candidates as K
from appl.v3 import corrections as C
from appl.v3 import walkforward as W


def rec(eid, family, dev_n, val_n, dev_p=0.5, val_p=0.5, mc=30, params=None, status="executed", dev=True):
    res = {"validation": {"diff_n_clusters": val_n, "diff_p": val_p, "diff_est": -0.01}}
    if dev:
        res["development"] = {"diff_n_clusters": dev_n, "diff_p": dev_p, "diff_est": 0.01}
    return {"experiment_id": eid, "family": family, "params": params or {}, "results": res, "status": status,
            "min_clusters": mc}


def test_out_of_sample_model_is_judged_on_validation_not_on_a_development_count_it_cannot_have():
    r = rec("C5|x", "C5_models", 0, 600, val_p=0.001, mc=20, dev=False, status="insufficient_clusters",
            params={"fit_on": "development", "evaluated_on": "validation"})
    assert C.evaluation_mode(r) == "out_of_sample"
    assert C.split_eligible(r, "validation") and not C.split_eligible(r, "development")


def test_validation_only_comparison_without_params_is_also_out_of_sample():
    r = rec("F|x", "F_models", 0, 39, mc=20, dev=False)
    assert C.evaluation_mode(r) == "out_of_sample" and C.split_eligible(r, "validation")


def test_each_split_is_judged_on_its_own_cluster_count():
    r = rec("C2|a", "C2_category", dev_n=10, val_n=25, mc=30, status="insufficient_clusters")
    assert not C.split_eligible(r, "development")      # too few development clusters
    assert C.split_eligible(r, "validation")           # enough validation clusters (>= min(30, 20))
    r2 = rec("C2|b", "C2_category", dev_n=100, val_n=5, mc=30)
    assert C.split_eligible(r2, "development") and not C.split_eligible(r2, "validation")


def test_repair_changes_the_correction_family_but_never_the_original_rule():
    c5 = rec("C5|a", "C5_models", 0, 600, val_p=0.0003, mc=20, dev=False, status="insufficient_clusters",
             params={"fit_on": "development", "evaluated_on": "validation"})
    others = [rec(f"C1|{i}", "C1_cells", 80, 60, 0.5, 0.5) for i in range(30)]
    recs = others + [c5]
    orig = C.global_bh(recs, 0.10, "original")["validation"]
    fixed = C.global_bh(recs, 0.10, "per_split")["validation"]
    assert orig["n_tests"] == 30 and fixed["n_tests"] == 31
    assert "C5|a" not in orig["q_by_id"] and fixed["q_by_id"]["C5|a"] < 0.10


def test_campaign_registers_out_of_sample_models_by_validation_clusters():
    from appl.calibration.run import Campaign
    c = Campaign.__new__(Campaign)
    c.min_cl, c.records = {"C5_models": 20}, []
    c.add("C5|t", "C5_models", "h", {}, {"validation": {"diff_n_clusters": 600}}, min_clusters=20, eval_split="validation")
    assert c.records[0]["status"] == "executed"
    c.add("C5|u", "C5_models", "h", {}, {"validation": {"diff_n_clusters": 5}}, min_clusters=20, eval_split="validation")
    assert c.records[1]["status"] == "insufficient_clusters"


def test_management_and_identity_families_can_never_be_candidates():
    recs = [rec("P|1", "P_management", 500, 500, 0.0001, 0.0001), rec("K|1", "K_consistency", 500, 500, 0.0001, 0.0001)]
    q = {"development": {"P|1": 0.001, "K|1": 0.001}, "validation": {"P|1": 0.001, "K|1": 0.001}}
    rows = K.screen(recs, q, 0.10)
    assert all(not r["eligible"] for r in rows)
    assert {r["kind"] for r in rows} == {K.MANAGEMENT, K.THEORETICAL}


def test_predictive_candidate_from_any_family_is_found_but_not_called_profitable():
    r = rec("W|1", "W_wallet", 80, 60, 0.001, 0.01)
    r["results"]["development"]["diff_est"], r["results"]["validation"]["diff_est"] = 0.05, 0.04
    q = {"development": {"W|1": 0.01}, "validation": {"W|1": 0.02}}
    row = K.screen([r], q, 0.10)[0]
    assert row["eligible"] and row["kind"] == K.PREDICTIVE and not row["promotable_to_economic"]


def test_training_rows_must_have_known_outcomes_before_the_decision_block():
    pool = pl.DataFrame({"closed_ts": [100, 200, 300, 400]})
    assert W.known_before(pool, 300, 0, legacy_v3=True)["closed_ts"].to_list() == [100, 200]       # 300 itself is not yet known
    day = 86400
    pool = pl.DataFrame({"closed_ts": [0, 1 * day, 3 * day]})
    assert W.known_before(pool, 3 * day, 2, legacy_v3=True)["closed_ts"].to_list() == [0]            # embargo pushes row 1 out


def test_future_walkforward_requires_actual_outcome_availability():
    import pytest
    with pytest.raises(ValueError, match="outcome_known_ts"):
        W.known_before(pl.DataFrame({"closed_ts": [10]}), 100, 0)
    rows = pl.DataFrame({"closed_ts": [10, 10, 10], "outcome_known_ts": [99, 100, None]})
    assert W.known_before(rows, 100, 0).height == 1


def test_event_weights_are_aligned_with_rows_whatever_the_row_order():
    """Regression: weights built from a join carry no ordering guarantee; a window expression keeps row order."""
    import numpy as np
    from appl.calibration import tables as T
    rng = np.random.default_rng(0)
    ev = rng.integers(0, 300, 5000)
    df = pl.DataFrame({"horizon": "24h", "event_id": [f"e{i}" for i in ev], "k": np.arange(5000)}).sample(fraction=1.0, shuffle=True, seed=3)
    w = T.event_weights(df)
    cnt = df.group_by("event_id").len()
    expect = 1.0 / df.join(cnt, on="event_id", how="left", maintain_order="left")["len"].to_numpy()
    assert np.array_equal(w, expect)
