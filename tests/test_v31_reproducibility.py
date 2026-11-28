"""V3.1: fingerprints are VERIFIED before a protected dataset opens, and configuration cannot drift silently
(audit finding 14: V3 stored a fingerprint and never compared it)."""
import json

import polars as pl
import pytest

from appl.v3 import a2_gate as G
from appl.v3 import fingerprint as F
from appl.v3 import run_all as R


def _project(tmp_cfg):
    root = tmp_cfg.root
    (root / "src/appl/v3").mkdir(parents=True, exist_ok=True)
    (root / "src/appl/v3/a.py").write_text("x = 1\n")
    (root / "data").mkdir(exist_ok=True)
    (root / "data/obs.parquet").write_bytes(b"observations-v1")
    (root / "config").mkdir(exist_ok=True)
    (root / "config/c.yaml").write_text("k: 1\n")
    d = tmp_cfg.path("data", "processed", "priceset_a2")
    d.mkdir(parents=True, exist_ok=True)
    pl.DataFrame({"cid": ["a"], "y_first": [1], "status": ["ok"]}).write_parquet(d / "outcomes_research.parquet")
    return root


def _freeze_with_fingerprint(tmp_cfg, model=None):
    root = _project(tmp_cfg)
    fp = F.fingerprint(root, [root / "data/obs.parquet"], [root / "config/c.yaml"], model or {"beta": [1.0]}, {"win": 1})
    G.freeze(tmp_cfg, {"k": 1.0, "fingerprint": fp})
    return root


def test_unchanged_inputs_verify_clean_and_the_gate_opens(tmp_cfg):
    _freeze_with_fingerprint(tmp_cfg)
    assert G.read_outcomes(tmp_cfg, model_states={"beta": [1.0]}, sampling_rules={"win": 1}, legacy_v3=True).height == 1


@pytest.mark.parametrize("mutate,needle", [
    (lambda r: (r / "data/obs.parquet").write_bytes(b"observations-v2"), "datasets:data/obs.parquet"),
    (lambda r: (r / "config/c.yaml").write_text("k: 2\n"), "configs:config/c.yaml"),
    (lambda r: (r / "src/appl/v3/a.py").write_text("x = 2\n"), "code:models"),
    (lambda r: (r / "data/obs.parquet").unlink(), "datasets:data/obs.parquet"),
])
def test_any_modified_frozen_input_makes_the_gate_refuse_before_any_outcome_is_read(tmp_cfg, mutate, needle):
    root = _freeze_with_fingerprint(tmp_cfg)
    mutate(root)
    with pytest.raises(G.A2Locked, match="frozen inputs changed") as e:
        G.read_outcomes(tmp_cfg, model_states={"beta": [1.0]}, sampling_rules={"win": 1}, legacy_v3=True)
    assert needle in str(e.value)
    assert not G.ledger_path(tmp_cfg).exists()                                 # nothing was ledgered: the refusal precedes the access


def test_a_different_model_than_the_frozen_one_is_refused(tmp_cfg):
    _freeze_with_fingerprint(tmp_cfg, model={"beta": [1.0]})
    with pytest.raises(G.A2Locked, match="model_parameters_sha256"):
        G.read_outcomes(tmp_cfg, model_states={"beta": [1.0000001]}, sampling_rules={"win": 1}, legacy_v3=True)


def test_verify_reports_every_difference_not_just_the_first(tmp_cfg):
    root = _freeze_with_fingerprint(tmp_cfg)
    stored = json.loads(tmp_cfg.path("experiments", "manifests", "frozen_v3_candidates.json").read_text())["body"]["fingerprint"]
    (root / "data/obs.parquet").write_bytes(b"x")
    (root / "config/c.yaml").write_text("k: 9\n")
    diff = F.verify(root, stored)
    assert "datasets:data/obs.parquet" in diff and "configs:config/c.yaml" in diff


def test_evaluator_parameters_come_from_the_frozen_manifest_and_drift_is_refused():
    body = {"latency_s": 600.0, "k": 1.0, "fee_mult": 1.0, "spread_mult": 1.0}
    assert R.frozen_params(body) == body
    with pytest.raises(R.ConfigDrift, match="k"):
        R.frozen_params({**body, "k": 2.0})                                     # the module constant says 1.0, the freeze says 2.0
    with pytest.raises(R.ConfigDrift, match="latency_s"):
        R.frozen_params({**body, "latency_s": 5.0})


def test_fingerprint_refuses_to_freeze_a_missing_material_input(tmp_cfg):
    root = _project(tmp_cfg)
    with pytest.raises(FileNotFoundError, match='missing'):
        F.fingerprint(root, [root / 'data/missing.parquet'], [])


def test_fingerprint_covers_new_runtime_modules(tmp_cfg):
    root = _project(tmp_cfg)
    extra = root / 'src/appl/validation/new_check.py'
    extra.parent.mkdir(parents=True, exist_ok=True)
    extra.write_text('x = 1\n')
    frozen = F.fingerprint(root, [], [])
    extra.write_text('x = 2\n')
    assert 'code:all_runtime' in F.verify(root, frozen)
