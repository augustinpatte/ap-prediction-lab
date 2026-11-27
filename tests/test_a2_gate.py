import json

import polars as pl
import pytest

from appl.v3 import a2_gate as G


def setup(tmp_cfg):
    d = tmp_cfg.path("data", "processed", "priceset_a2")
    d.mkdir(parents=True)
    pl.DataFrame({"cid": ["a"], "y_first": [1], "status": ["ok"]}).write_parquet(d / "outcomes_research.parquet")
    return d


def test_locked_without_a_frozen_manifest(tmp_cfg):
    setup(tmp_cfg)
    with pytest.raises(G.A2Locked):
        G.read_outcomes(tmp_cfg)


def test_opens_once_for_a_frozen_manifest_then_refuses_the_same_configuration(tmp_cfg):
    setup(tmp_cfg)
    G.freeze(tmp_cfg, {"k": 1.0, "model": [1, 2, 3]})
    assert G.read_outcomes(tmp_cfg).height == 1
    with pytest.raises(G.A2Locked, match="already evaluated"):
        G.read_outcomes(tmp_cfg)
    G.freeze(tmp_cfg, {"k": 1.0, "model": [1, 2, 4]})              # a new freeze is a new configuration
    assert G.read_outcomes(tmp_cfg).height == 1


def test_modified_manifest_is_rejected(tmp_cfg):
    setup(tmp_cfg)
    G.freeze(tmp_cfg, {"k": 1.0})
    p = tmp_cfg.path("experiments", "manifests", "frozen_v3_candidates.json")
    doc = json.loads(p.read_text())
    doc["body"]["k"] = 0.5
    p.write_text(json.dumps(doc))
    with pytest.raises(G.A2Locked, match="modified"):
        G.read_outcomes(tmp_cfg)


def test_empty_manifest_is_rejected(tmp_cfg):
    setup(tmp_cfg)
    p = tmp_cfg.path("experiments", "manifests", "frozen_v3_candidates.json")
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({"body": {}, "body_sha256": G.manifest_hash({})}))
    with pytest.raises(G.A2Locked):
        G.read_outcomes(tmp_cfg)
