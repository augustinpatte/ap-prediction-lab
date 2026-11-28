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


def test_strict_path_rejects_missing_material_fingerprint_before_access(tmp_cfg):
    setup(tmp_cfg)
    G.freeze(tmp_cfg, {'k': 1.0})
    with pytest.raises(G.A2Locked, match='requires a fingerprint'):
        G.read_outcomes(tmp_cfg, model_states={}, sampling_rules={})
    assert not G.ledger_path(tmp_cfg).exists()


def test_opens_once_then_refuses_the_same_configuration(tmp_cfg):
    setup(tmp_cfg)
    G.freeze(tmp_cfg, {"k": 1.0, "model": [1, 2, 3]})
    assert G.read_outcomes(tmp_cfg, legacy_v3=True).height == 1
    with pytest.raises(G.A2Locked, match="consumed"):
        G.read_outcomes(tmp_cfg)


def test_a_new_freeze_does_not_reopen_a_consumed_dataset(tmp_cfg):
    """V3 allowed one access per configuration hash and A2 was opened four times. Statistical independence cannot be restored by
    changing a hash (audit finding 11), so access is per dataset."""
    setup(tmp_cfg)
    G.freeze(tmp_cfg, {"k": 1.0, "model": [1, 2, 3]})
    G.read_outcomes(tmp_cfg, legacy_v3=True)
    G.freeze(tmp_cfg, {"k": 1.0, "model": [1, 2, 4]})
    with pytest.raises(G.A2Consumed):
        G.read_outcomes(tmp_cfg)


def test_a_ledger_without_a_consumed_marker_still_locks_the_dataset(tmp_cfg):
    setup(tmp_cfg)
    led = G.ledger_path(tmp_cfg)
    led.parent.mkdir(parents=True, exist_ok=True)
    led.write_text(json.dumps({"utc": "x", "body_sha256": "old", "frozen_utc": "y"}) + "\n")
    G.freeze(tmp_cfg, {"k": 2.0})
    with pytest.raises(G.A2Consumed, match="already accessed 1"):
        G.read_outcomes(tmp_cfg)
    assert G.consumed_path(tmp_cfg).exists()                                   # the refusal itself records the consequence
    assert led.read_text().count("\n") == 1                                    # the ledger is never rewritten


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
