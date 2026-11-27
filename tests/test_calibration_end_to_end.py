"""Whole V2 calibration chain on synthetic data with KNOWN truth (positive control and null)."""
import numpy as np

from appl.calibration import observations, run
from appl.priceset import build
from appl.synthetic.priceset import generate


def go(tmp_cfg, bias, n_events=900, seed=0):
    generate(tmp_cfg, n_events=n_events, seed=seed, bias=bias)
    build.build(tmp_cfg, progress=lambda *_: None)
    observations.build_all(tmp_cfg, progress=lambda *_: None)
    c = run.Campaign(tmp_cfg, B=300)
    return c, c.run()


def test_calibrated_market_yields_no_candidate_and_planted_bias_is_found(tmp_path_factory):
    import shutil
    from appl.config import Config, project_root
    def fresh(name):
        d = tmp_path_factory.mktemp(name)
        shutil.copytree(project_root() / "config", d / "config")
        return Config(d)

    # null: perfectly calibrated at every price
    c0, r0 = go(fresh("null"), lambda p: 0.0)
    p1 = r0["primary_C1_P1"]["primary_calibration_subset_weighted"]["development"]
    assert p1["diff_lo"] < 0 < p1["diff_hi"]
    assert r0["frozen_candidates_passing_both"] == []

    # planted overpricing of favorites: contracts priced about 90 cents win only about 82 percent
    bias = lambda p: -0.08 if 0.85 <= p <= 0.95 else 0.0
    c1, r1 = go(fresh("bias"), bias, n_events=2400, seed=1)
    for s in ("development", "validation"):
        cell = r1["primary_C1_P1"]["primary_calibration_subset_weighted"][s]
        assert cell["diff_hi"] < 0, s                         # detected in both splits
        assert abs(cell["diff_est"] + 0.08) < 0.04
        # accurate-looking is not profitable: buying the overpriced contract loses, buying the complement can win
        assert cell["net_buy"]["est"] < 0
    ids = {x["experiment_id"] for x in r1["frozen_candidates_passing_both"]}
    assert any(i.startswith("C1|72h|0.90") for i in ids) or any(i.startswith("C1|") and "|0.90|" in i for i in ids)


def test_no_final_period_rows_can_enter(tmp_cfg):
    import pytest
    generate(tmp_cfg, n_events=20)
    # corrupt: mark one raw research event as final -> the builder must refuse
    f = tmp_cfg.path("data", "raw", "priceset", "events.jsonl")
    lines = f.read_text().splitlines()
    import json
    e = json.loads(lines[0]); e["split"] = "final"; lines[0] = json.dumps(e)
    f.write_text("\n".join(lines) + "\n")
    with pytest.raises(AssertionError):
        build.build(tmp_cfg, progress=lambda *_: None)
