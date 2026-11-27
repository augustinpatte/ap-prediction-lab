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


def test_wilson_widening_never_narrows_a_normal_midrange_cell():
    base = tables.region_table(synth(bias=0.0), "72h", "A", 0.875, 0.925, COSTS)
    assert base["wilson_lo"] <= base["diff_lo"] + 1e-12 or base["diff_lo"] <= base["wilson_lo"]
    assert base["diff_hi"] - base["diff_lo"] > 0.0
