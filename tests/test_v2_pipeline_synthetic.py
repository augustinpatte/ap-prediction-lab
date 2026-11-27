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
    assert all(json.loads(x)["campaign"] == "V2" for x in reg) and len(reg) == f["n_registered"]
