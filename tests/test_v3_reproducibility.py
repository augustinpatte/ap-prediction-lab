import json

import numpy as np
import polars as pl

from appl.calibration import models as M
from appl.v3 import fingerprint as F


def data(n=600, seed=0):
    rng = np.random.default_rng(seed)
    p = rng.uniform(0.05, 0.95, n)
    y = (rng.random(n) < np.clip(p * 0.9 + 0.05, 0, 1)).astype(float)
    return pl.DataFrame({"p": p, "y": y, "category": rng.choice(["a", "b", "c"], n), "event_id": [f"e{i // 2}" for i in range(n)],
                         "vol_72h": rng.random(n), "actfrac_72h": rng.random(n)})


def test_every_fitted_model_round_trips_through_json_with_identical_predictions():
    d = data()
    w = np.ones(d.height)
    test = data(200, seed=9).with_columns(pl.Series("category", ["a", "b", "c", "zzz"] * 50))      # includes an unseen category
    for name in ("identity", "logistic", "isotonic", "hierarchical", "regime"):
        m = M.MODELS[name]().fit(d, w)
        blob = json.dumps(M.model_state(m))                        # must be plain JSON
        m2 = M.model_from_state(json.loads(blob))
        assert np.array_equal(m.predict(test), m2.predict(test)), name


def test_isotonic_state_clips_outside_the_fitted_range():
    d = data()
    m = M.MODELS["isotonic"]().fit(d, np.ones(d.height))
    m2 = M.model_from_state(json.loads(json.dumps(M.model_state(m))))
    edge = d.head(2).with_columns(pl.Series("p", [0.0001, 0.9999]))
    assert np.array_equal(m.predict(edge), m2.predict(edge))


def test_fingerprint_changes_when_any_material_component_changes(tmp_path):
    root = tmp_path
    (root / "src/appl/v3").mkdir(parents=True)
    (root / "src/appl/v3/a.py").write_text("x=1")
    ds = root / "d.parquet"
    ds.write_bytes(b"1")
    cfg = root / "c.yaml"
    cfg.write_text("a: 1")
    base = F.fingerprint(root, [ds], [cfg], {"m": [1]}, {"k": 1})
    assert F.compare(base, F.fingerprint(root, [ds], [cfg], {"m": [1]}, {"k": 1})) == []
    ds.write_bytes(b"2")
    assert any(x.startswith("datasets") for x in F.compare(base, F.fingerprint(root, [ds], [cfg], {"m": [1]}, {"k": 1})))
    ds.write_bytes(b"1")
    assert F.compare(base, F.fingerprint(root, [ds], [cfg], {"m": [2]}, {"k": 1})) == ["model_parameters_sha256"]
    assert F.compare(base, F.fingerprint(root, [ds], [cfg], {"m": [1]}, {"k": 2})) == ["sampling_rules_sha256"]
    (root / "src/appl/v3/a.py").write_text("x=2")
    assert "code:models" in F.compare(base, F.fingerprint(root, [ds], [cfg], {"m": [1]}, {"k": 1}))
