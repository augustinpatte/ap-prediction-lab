"""Management, consistency, finalize and report on synthetic dataset A (machinery test, not a result)."""
import json
import shutil

from appl import v2
from appl.calibration import observations, run
from appl.config import Config, project_root
from appl.priceset import build
from appl.reporting import report_v2
from appl.synthetic.priceset import generate


def test_pipeline_from_raw_to_report(tmp_path):
    shutil.copytree(project_root() / "config", tmp_path / "config")
    cfg = Config(tmp_path)
    generate(cfg, n_events=500, seed=3, bias=lambda p: -0.06 if 0.85 <= p <= 0.95 else 0.0)
    build.build(cfg, progress=lambda *_: None)
    observations.build_all(cfg, progress=lambda *_: None)
    c = run.Campaign(cfg, B=200)
    run.save(cfg, c.run())
    m = v2.management(cfg, None, B=40)
    assert m["records"] and all(r["family"] == "P_management" for r in m["records"])
    # identical entries: hold is the reference and policy comparisons are paired
    e1 = [r for r in m["records"] if r["params"]["policy"] == "hold"]
    assert e1 == []                                              # hold is the base, never compared with itself
    k = v2.consistency(cfg, B=100)
    assert k["records"] and "THEORETICAL" in k["labels"]
    f = v2.finalize(cfg)
    assert f["n_registered"] >= 300 and f["holdout"]["opened"] is False
    path = report_v2.build(cfg)
    text = path.read_text()
    assert "—" not in text and "EXECUTION" in text and "No order was placed" in text
    assert (tmp_path / "reports" / "v2_calibration_curves.html").exists()
    reg = (tmp_path / "experiments" / "results" / "registry.jsonl").read_text().splitlines()
    rows = [json.loads(x) for x in reg]
    assert all(r["campaign"] == "V2" for r in rows)
    assert len([r for r in rows if r.get("kind") != "finalize"]) == f["n_registered"]
    assert [r for r in rows if r.get("kind") == "finalize"]          # the correction is audited in the registry


def test_global_correction_ignores_splits_with_too_few_clusters(tmp_path):
    """Regression (V2-A5): a validation test with 3 clusters and a tiny robust p must not enter the correction."""
    import shutil
    shutil.copytree(project_root() / "config", tmp_path / "config")
    cfg = Config(tmp_path)
    d = tmp_path / "experiments" / "results"
    d.mkdir(parents=True)
    def rec(eid, dev_p, dev_n, val_p, val_n):
        return {"experiment_id": eid, "family": "W_wallet", "status": "executed", "min_clusters": 20, "hypothesis": "h", "params": {},
                "results": {"development": {"diff_p": dev_p, "diff_n_clusters": dev_n}, "validation": {"diff_p": val_p, "diff_n_clusters": val_n}}}
    recs = [rec("tiny_val", 0.5, 40, 1e-9, 3)] + [rec(f"r{i}", 0.4 + i / 100, 40, 0.5, 40) for i in range(20)]
    (d / "v2_wallet.json").write_text(json.dumps({"records": recs}))
    f = v2.finalize(cfg)
    q = f["global_bh"]["validation"]["q_by_id"]
    assert "tiny_val" not in q and f["global_bh"]["validation"]["n_tests"] == 20
    assert f["global_bh"]["validation"]["n_q_below_0.10"] == 0
