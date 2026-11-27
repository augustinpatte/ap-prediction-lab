import numpy as np
import polars as pl

from appl.calibration import tables
from appl.calibration.stats import contrast_summary, ratio_summary

COSTS = {"fee_rate_by_category": {"other": 0.05, "x": 0.0}, "base_half_spread": 0.01,
         "half_spread_grid": [0.0, 0.01], "fee_multiplier_grid": [0.0, 1.0]}


def synth(n_events=400, per=3, bias=0.0, seed=1):
    rng = np.random.default_rng(seed)
    rows = []
    for e in range(n_events):
        for k in range(per):
            p = float(np.clip(rng.uniform(0.86, 0.92), 0, 1))
            y = float(rng.random() < p + bias)
            rows.append({"event_id": f"e{e}", "cid": f"c{e}_{k}", "category": "x", "horizon": "72h", "p": p, "y": y,
                         "month": f"2026-0{1 + e % 6}"})
    return pl.DataFrame(rows)


def test_calibrated_market_shows_no_difference_and_biased_market_does():
    ok = tables.region_table(synth(bias=0.0), "72h", "A", 0.875, 0.925, COSTS)
    assert ok["diff_lo"] < 0 < ok["diff_hi"] and ok["diff_p"] > 0.01
    bad = tables.region_table(synth(bias=-0.06, seed=2), "72h", "A", 0.875, 0.925, COSTS)
    assert bad["diff_hi"] < 0 and bad["diff_p"] < 0.001


def test_complement_side_mirrors_the_difference_exactly():
    df = synth(bias=-0.05, seed=3)
    a = tables.region_table(df, "72h", "A", 0.0, 1.0, COSTS)
    b = tables.region_table(df, "72h", "B", 0.0, 1.0, COSTS)
    assert abs(a["diff_est"] + b["diff_est"]) < 1e-12           # YES and NO are complementary
    assert abs(a["brier"] - b["brier"]) < 1e-12


def test_high_success_rate_is_not_a_profit_at_a_high_price():
    # 95% success at a 98 cent price: accurate-looking, economically negative before any fee
    n = 4000
    rng = np.random.default_rng(0)
    df = pl.DataFrame({"event_id": [f"e{i}" for i in range(n)], "cid": [f"c{i}" for i in range(n)], "category": "x",
                       "horizon": "72h", "p": 0.98, "y": (rng.random(n) < 0.95).astype(float), "month": "2026-01"})
    r = tables.region_table(df, "72h", "A", 0.975, 0.985, COSTS)
    assert r["freq"] > 0.93 and r["net_buy"]["est"] < -0.02 and r["net_buy"]["hi"] < 0


def test_one_event_with_many_markets_counts_once():
    rows = []
    for k in range(50):     # one huge event, all markets resolve the same way
        rows.append({"event_id": "big", "cid": f"b{k}", "category": "x", "horizon": "72h", "p": 0.9, "y": 0.0, "month": "2026-01"})
    for e in range(49):
        rows.append({"event_id": f"s{e}", "cid": f"s{e}", "category": "x", "horizon": "72h", "p": 0.9, "y": 1.0, "month": "2026-01"})
    df = pl.DataFrame(rows)
    r = tables.region_table(df, "72h", "A", 0.875, 0.925, COSTS)
    assert r["diff_n_clusters"] == 50 and r["n_obs"] == 99
    # weighted: big event weighs 1 of 50 total, so frequency is about 49/50
    assert 0.95 < r["freq"] < 0.99


def test_contrast_uses_whole_clusters_and_matches_the_difference_of_ratios():
    rng = np.random.default_rng(0)
    c = np.repeat(np.arange(200), 3)
    a = rng.normal(0.02, 0.1, c.size)
    b = rng.normal(0.00, 0.1, c.size)
    w = np.ones(c.size)
    r = contrast_summary({"a": (a, w, c), "b": (b, w, c)}, {"a": 1, "b": -1})
    assert abs(r["est"] - (a.mean() - b.mean())) < 1e-9
    assert r["lo"] < r["est"] < r["hi"]


def test_all_wins_in_a_cell_does_not_produce_a_hairline_interval_or_a_tiny_p():
    # 9 of 9 contracts priced at 0.97 win. The bootstrap alone gives a hairline CI; honest uncertainty is a binomial one.
    rows = [{"event_id": f"e{i}", "cid": f"c{i}", "category": "x", "horizon": "72h", "p": 0.97, "y": 1.0, "month": "2026-01"}
            for i in range(9)]
    r = tables.region_table(pl.DataFrame(rows), "72h", "A", 0.96, 0.975, COSTS)
    assert r["freq"] == 1.0
    assert r["diff_lo"] < -0.15 and r["diff_hi"] > 0.02         # includes the 'perfectly priced' and 'badly overpriced' worlds
    assert r["diff_p"] > 0.5 and r["net_buy"]["lo"] < -0.15      # not significant, not a profitable rule
    assert r["n_eff_events"] == 9


def test_interval_is_never_narrower_than_the_bootstrap_it_is_built_on():
    # Real property (the V2 version of this test was a tautology): the reported interval contains the plain
    # cluster-bootstrap interval, so the extra method can only widen it.
    df = synth(bias=0.0)
    r = tables.region_table(df, "72h", "A", 0.875, 0.925, COSTS)
    d = df.filter(pl.col("horizon") == "72h")
    w = tables.event_weights(d)
    v = tables.contract_view(d, "A")
    m = tables.region_mask(v["q"].to_numpy(), 0.875, 0.925)
    boot = ratio_summary((v["z"].to_numpy() - v["q"].to_numpy())[m], w[m], v["event_id"].to_numpy()[m], 2000, 0)
    assert r["diff_lo"] <= boot["lo"] + 1e-12 and r["diff_hi"] >= boot["hi"] - 1e-12
    assert r["diff_hi"] - r["diff_lo"] > boot["hi"] - boot["lo"] - 1e-12


def test_score_interval_equals_wilson_for_equal_probability_independent_events():
    from scipy import stats as sps
    from appl.calibration.stats import event_level_binary
    n, k, q0 = 40, 31, 0.9
    z = np.array([1.0] * k + [0.0] * (n - k))
    r = event_level_binary(np.full(n, q0), z, np.ones(n), np.arange(n), B=200)
    ci = sps.binomtest(k, n).proportion_ci(confidence_level=0.95, method="wilson")
    assert abs(r["score_lo"] - (ci.low - q0)) < 2e-3 and abs(r["score_hi"] - (ci.high - q0)) < 2e-3


def _null_world(rng, n_events=60, heterogeneous=True, clustered=True):
    q, z, w, cl = [], [], [], []
    for e in range(n_events):
        k = 1 + int(rng.integers(0, 4 if clustered else 1))
        base = rng.uniform(0.6, 0.98) if heterogeneous else 0.9
        u = rng.random()                                   # one draw per event: comonotone dependence
        for _ in range(k):
            qi = float(np.clip(base + rng.normal(0, 0.02), 0.5, 0.99))
            q.append(qi), z.append(float(u < qi)), w.append(1.0 / k), cl.append(e)
    return np.array(q), np.array(z), np.array(w), np.array(cl)


def test_event_level_test_is_not_anticonservative_under_a_calibrated_clustered_null():
    # Simulation: heterogeneous prices, calibrated by construction, markets of an event perfectly dependent.
    # The false-positive rate at 5% must not be materially above 5%, and the interval must cover the true 0.
    from appl.calibration.stats import event_level_binary
    rng = np.random.default_rng(11)
    rej = cover = 0
    reps = 150
    for i in range(reps):
        q, z, w, cl = _null_world(rng)
        r = event_level_binary(q, z, w, cl, B=400, seed=i)
        rej += r["p"] < 0.05
        cover += r["lo"] <= 0 <= r["hi"]
    assert rej / reps <= 0.09          # nominal 0.05, binomial noise at 150 reps
    assert cover / reps >= 0.93


def test_event_level_test_has_power_against_a_real_bias():
    from appl.calibration.stats import event_level_binary
    rng = np.random.default_rng(5)
    q, z, w, cl = _null_world(rng, n_events=400, clustered=False)
    z = (rng.random(len(q)) < np.clip(q - 0.08, 0, 1)).astype(float)       # contracts win 8 cents less than priced
    r = event_level_binary(q, z, w, cl, B=1000)
    assert r["p"] < 0.01 and r["hi"] < 0
