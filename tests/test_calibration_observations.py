"""Point-in-time guarantees of the observation builder."""
import copy
import pathlib

import pytest

import numpy as np

from appl.calibration import observations as ob

E = 1_800_000_000


def grid(start, end, step, f):
    t = np.arange(start, end, step)
    return ob.Series(t, np.array([f(x) for x in t]))


def market(**kw):
    m = {"cid": "c", "event_id": "e", "category": "x", "split": "development", "calib": True, "yes_no_labels": True,
         "start_ts": E - 60 * 86400, "end_ts": E, "closed_ts": E - 3600 * 12}
    m.update(kw)
    return m


def series():
    rng = np.random.default_rng(1)
    walk = lambda n: np.clip(0.5 + np.cumsum(rng.normal(0, 0.01, n)), 0.02, 0.98)
    d = ob.Series(np.arange(E - 60 * 86400, E, 86400), walk(60))
    h = ob.Series(np.arange(E - 14 * 86400, E, 3600), walk(14 * 24))
    m5 = ob.Series(np.arange(E - 2 * 86400, E, 300), walk(2 * 288))
    return {"d": d, "h": h, "m": m5}


def test_nothing_after_t_can_change_an_observation():
    s = series()
    rows, _ = ob.build_for_market(market(), s)
    assert rows
    for r in rows:
        s2 = copy.deepcopy(s)
        for k in s2:
            late = s2[k].t > r["t"]
            s2[k].p[late] = 0.987654        # rewrite the entire future
        rows2, _ = ob.build_for_market(market(), s2)
        r2 = next(x for x in rows2 if x["horizon"] == r["horizon"])
        for key in r:
            if key in ("stale24", "extreme_stable") or isinstance(r[key], str):
                assert r[key] == r2[key], (r["horizon"], key)
            else:
                a, b = r[key], r2[key]
                assert (a is None and b is None) or abs(a - b) < 1e-12, (r["horizon"], key)


def test_actual_resolution_time_is_never_a_decision_time_but_open_status_is_checked():
    s = series()
    # market closed 100 days before scheduled end: no horizon can use it
    rows, why = ob.build_for_market(market(closed_ts=E - 100 * 86400), s)
    assert rows == [] and all(k[1] == "closed_before_t" for k in why)
    # moving closedTime later (still after every t) must not change any observation
    a, _ = ob.build_for_market(market(closed_ts=E - 1800), s)
    b, _ = ob.build_for_market(market(closed_ts=E + 999999), s)
    assert a == b


def test_finest_series_covering_t_is_used_and_old_values_are_rejected():
    s = series()
    rows, _ = ob.build_for_market(market(closed_ts=E - 600), s)
    kinds = {r["horizon"]: r["price_kind"] for r in rows}
    assert kinds["1h"] == "m" and kinds["6h"] == "m" and kinds["24h"] == "m" and kinds["72h"] == "h"
    assert kinds["14d"] == "h" and kinds["30d"] == "d"   # hourly grid starts exactly at E-14d
    # stale grid: last hourly value 5 hours before t is rejected and the market falls back or is excluded
    s2 = copy.deepcopy(s)
    cut = E - 24 * 3600 - 5 * 3600
    for k in ("h", "m"):
        s2[k] = ob.Series(s2[k].t[s2[k].t < cut], s2[k].p[s2[k].t < cut])
    rows2, _ = ob.build_for_market(market(closed_ts=E - 600), s2)
    r24 = next(r for r in rows2 if r["horizon"] == "24h")
    assert r24["price_kind"] == "d" and r24["age_s"] <= ob.MAX_AGE["d"]


def test_too_young_markets_are_excluded_and_counted():
    rows, why = ob.build_for_market(market(start_ts=E - 3 * 86400), series())
    assert {r["horizon"] for r in rows} <= {"24h", "6h", "1h"} - set()
    assert why[("30d", "too_young_or_no_start")] == 1


def test_only_the_outcome_gateway_reads_the_outcome_file():
    root = pathlib.Path(__file__).resolve().parents[1] / "src" / "appl"
    bad = []
    for f in root.rglob("*.py"):
        text = f.read_text()
        if "OUTCOME_FILE" in text:
            bad.append(f.name)
    # V3: v3/a2_gate.py is the one sanctioned reader of the A2 (independent test) outcome file, behind a frozen-manifest gate
    assert sorted(bad) == ["a2_gate.py", "build.py", "cal_outcomes.py"]
    gate = (root / "v3" / "a2_gate.py").read_text()
    assert 'NAME = "priceset_a2"' in gate and "processed_dir(cfg, NAME)" in gate


def test_v2_outcome_reader_cannot_see_the_a2_outcome_file(tmp_cfg):
    import polars as pl
    from appl.validation import cal_outcomes
    d = tmp_cfg.path("data", "processed", "priceset_a2")
    d.mkdir(parents=True)
    pl.DataFrame({"cid": ["a"], "y_first": [1], "status": ["ok"]}).write_parquet(d / "outcomes_research.parquet")
    with pytest.raises(FileNotFoundError):
        cal_outcomes.load(tmp_cfg)               # looks only in data/processed/priceset
