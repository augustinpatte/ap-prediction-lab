import numpy as np
import pytest

from appl.statistics import core as st
from appl.statistics.matching import ControlPool
from appl.validation import gates


def test_benjamini_hochberg_known_values():
    q = st.benjamini_hochberg([0.01, 0.04, 0.03, 0.005, np.nan])
    np.testing.assert_allclose(q[:4], [0.02, 0.04, 0.04, 0.02])
    assert np.isnan(q[4])


def test_many_null_tests_rarely_survive_fdr():
    """With every hypothesis null, BH at q=0.10 rejects anything in at most ~10% of campaigns,
    while uncorrected p<0.05 'finds' something in essentially all of them."""
    raw_hits, bh_hits, runs = 0, 0, 1000
    for seed in range(runs):
        p = np.random.default_rng(seed).random(300)
        raw_hits += (p < 0.05).any()
        bh_hits += (st.benjamini_hochberg(p) < 0.10).any()
    assert raw_hits / runs > 0.99
    assert bh_hits / runs < 0.13


def test_causal_weights_depend_only_on_the_past():
    w = st.causal_weights(["a", "a", "b", "a"], m=10)
    np.testing.assert_allclose(w, [1, 10 / 11, 1, 10 / 12])
    np.testing.assert_allclose(st.causal_weights(["a", "a"], m=10), w[:2])


def test_equal_cluster_mean_is_biased_and_causal_weighting_is_not():
    """Regression for the bias found by the synthetic calibration. Fair coin edges, but the number
    of signals in a cluster depends on how the FIRST one turned out."""
    rng = np.random.default_rng(3)
    values, clusters = [], []
    for c in range(6000):
        first = rng.choice([-1.0, 1.0])
        extra = 0 if first > 0 else 9                  # losers fire again, winners stop
        seq = [first] + list(rng.choice([-1.0, 1.0], extra))
        values += seq
        clusters += [c] * len(seq)
    _, cm = st.cluster_means(values, clusters)
    assert cm.mean() > 0.4                             # large fake edge
    assert abs(st.weighted_mean(values, clusters, st.causal_weights(clusters))) < 0.03


def test_cluster_is_the_unit_not_the_trade():
    values = np.r_[np.full(10_000, 1.0), np.zeros(9)]
    clusters = np.r_[np.zeros(10_000, int), np.arange(1, 10)]
    _, cm = st.cluster_means(values, clusters)
    assert cm.size == 10 and st.sign_flip_pvalue(cm, 2000) > 0.05


def test_reproducible_with_fixed_seed():
    x = np.random.default_rng(1).normal(0.1, 1, 80)
    assert st.bootstrap_ci(x, 500, 5) == st.bootstrap_ci(x, 500, 5)
    assert st.sign_flip_pvalue(x, 500, 5) == st.sign_flip_pvalue(x, 500, 5)
    w = np.ones(80)
    assert st.ratio_bootstrap_ci(x, w, 500, 2) == st.ratio_bootstrap_ci(x, w, 500, 2)


def test_deflated_sharpe_penalizes_many_trials():
    r = np.random.default_rng(2).normal(0.2, 1, 100)
    few = st.deflated_sharpe(r, np.random.default_rng(1).normal(0, 0.1, 3))["dsr"]
    many = st.deflated_sharpe(r, np.random.default_rng(1).normal(0, 0.1, 500))["dsr"]
    assert many < few


def test_pbo_high_for_noise_low_for_a_real_winner():
    noise = np.random.default_rng(4).normal(0, 1, (200, 30))
    real = noise.copy()
    real[:, 0] += 1.0
    assert st.pbo_cscv(real)["pbo"] < 0.05 < st.pbo_cscv(noise)["pbo"]


def test_control_pool_leaves_own_cluster_out():
    keys = np.array(["k"] * 4, dtype=object)
    pool = ControlPool(keys, np.array(["a", "b", "c", "d"], dtype=object), np.array([10.0, 1, 2, 3]),
                       np.ones(4), min_clusters=3)
    assert pool.expected(keys[:1], np.array(["a"], dtype=object))[0] == pytest.approx(2.0)


def test_probability_scores():
    assert st.brier(0.7, 1) == pytest.approx(0.09)
    table = st.reliability([0.8] * 10, [1] * 8 + [0] * 2)
    assert st.ece(table) == pytest.approx(0.0)


CFG = {"min_clusters_conclusive": 20, "fdr_q": 0.10}


def res(net, clusters, gross=0.01):
    return {"net": {"mean": net, "clusters": clusters, "ci": [net - 0.1, net + 0.1]}, "gross": {"mean": gross}}


def test_gates():
    assert gates.classify(res(0.05, 5), None, 0.01, CFG, {})[0] == "INCONCLUSIVE"
    assert gates.classify(res(-0.01, 80), res(0.1, 30), 0.99, CFG, {})[0] == "FAILED"
    assert gates.classify(res(0.05, 80), res(0.1, 30), 0.5, CFG, {})[0] == "INCONCLUSIVE"
    assert gates.classify(res(0.05, 80), res(-0.01, 30), 0.01, CFG, {})[0] == "FAILED"
    assert gates.classify(res(0.05, 80), res(0.02, 30), 0.01, CFG, {})[0] == "PROMISING_RESEARCH"
    assert gates.final_decision(["FAILED"], False, False, False)[0] == "A"
    assert gates.final_decision(["FAILED"], True, False, False)[0] == "B"


def test_degenerate_trials_do_not_inflate_the_deflated_sharpe_benchmark():
    """Regression: tiny-sample trials produced an expected null Sharpe of 3.7 per cluster."""
    from appl.validation.analyses import overfitting_diagnostics
    rng = np.random.default_rng(0)
    order = [f"c{i}" for i in range(40)]
    contribs = {f"s{j}": (np.array(order), rng.normal(0, 1, 40), np.ones(40)) for j in range(10)}
    contribs["tiny"] = (np.array(order[:2]), np.array([1.0, 1.0001]), np.ones(2))
    out = overfitting_diagnostics(contribs, order, 20)
    assert out["deflated_sharpe"]["expected_max_sharpe_null"] < 1.0
