import json

import numpy as np
import polars as pl
import pytest

from appl.entry_models import em1, pricing


def world(n=3000, seed=0, bias=0.0, slope=1.0):
    rng = np.random.default_rng(seed)
    p = rng.uniform(0.05, 0.95, n)
    z = slope * np.log(p / (1 - p)) + bias
    y = (rng.random(n) < 1 / (1 + np.exp(-z))).astype(float)
    return pl.DataFrame({"p": p, "y": y, "category": rng.choice(["a", "b"], n), "event_id": [f"e{i}" for i in range(n)],
                         "horizon": "24h", "vol_72h": rng.random(n), "actfrac_72h": rng.random(n)})


def test_calibrated_world_keeps_the_market_price_and_a_biased_world_is_learned():
    d = world()
    m = em1.EM1().fit(d, np.ones(d.height))
    ph, se = m.predict(d)
    assert abs(np.mean(ph) - np.mean(d["p"].to_numpy())) < 0.01 and np.all(se > 0)
    biased = world(bias=0.8, seed=1)
    mb = em1.EM1().fit(biased, np.ones(biased.height))
    assert abs(mb.beta[0] - 0.8) < 0.25            # intercept recovers the shift (ridge shrinks slightly)


def test_state_round_trip_is_bit_identical_through_json_for_em1_and_em2():
    d = world()
    for regime in (False, True):
        m = em1.EM1(regime).fit(d, np.ones(d.height))
        m2 = em1.EM1.from_state(json.loads(json.dumps(m.state())))
        a, b = m.predict(d), m2.predict(d)
        assert np.array_equal(a[0], b[0]) and np.array_equal(a[1], b[1])


def test_identical_inputs_give_identical_outputs_and_se_shrinks_with_data():
    d = world(4000)
    big = em1.EM1().fit(d, np.ones(d.height))
    small = em1.EM1().fit(d.head(300), np.ones(300))
    t = d.head(50)
    assert np.array_equal(big.predict(t)[0], big.predict(t)[0])
    assert big.predict(t)[1].mean() < small.predict(t)[1].mean()


def test_input_range_and_unseen_category_are_flagged():
    d = world()
    m = em1.EM1().fit(d, np.ones(d.height))
    t = pl.DataFrame({"p": [0.5, 0.995, 0.5], "category": ["a", "a", "zzz"], "event_id": ["x", "y", "z"], "y": [1.0, 1.0, 1.0],
                      "horizon": "24h", "vol_72h": [0.1] * 3, "actfrac_72h": [0.1] * 3})
    assert m.in_range(t).tolist() == [True, False, False]


def test_ceiling_has_zero_ev_at_the_ceiling_and_refuses_when_no_price_works():
    c = pricing.price_ceiling(0.70, 0.02, 1.0, 0.05)
    v = 0.70 - 0.02
    assert pricing.ev_at(v, c, 0.05) == pytest.approx(0.0, abs=1e-9)
    assert c < v                                      # fees make the ceiling strictly lower than the conservative value
    assert pricing.price_ceiling(0.01, 0.02, 1.0, 0.05) is None
    assert pricing.price_ceiling(0.7, 0.0, 1.0, 0.05, mult=2.0) < pricing.price_ceiling(0.7, 0.0, 1.0, 0.05, mult=1.0)
    assert pricing.price_ceiling(0.7, 0.1, 1.0, 0.0) < pricing.price_ceiling(0.7, 0.0, 1.0, 0.0)   # uncertainty lowers it


def test_ceiling_is_monotone_in_the_probability():
    cs = [pricing.price_ceiling(p, 0.02, 1.0, 0.05) for p in np.linspace(0.1, 0.95, 20)]
    assert all(b > a for a, b in zip(cs, cs[1:]))
