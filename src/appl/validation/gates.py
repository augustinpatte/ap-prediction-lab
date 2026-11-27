"""Pre-registered status rules. Strategy code cannot override them."""
from __future__ import annotations

STATUSES = ("INVALID_DATA", "FAILED", "INCONCLUSIVE", "PROMISING_RESEARCH", "HISTORICALLY_VALIDATED",
            "PROSPECTIVE_VALIDATION_PENDING", "PROSPECTIVELY_VALIDATED")


def _get(d, *keys):
    for k in keys:
        if d is None:
            return None
        d = d.get(k)
    return d


def classify(dev: dict | None, val: dict | None, q_net_dev, cfg_stats: dict, prereg: dict) -> tuple[str, str]:
    """Return (status, reason). Never returns a status above PROMISING_RESEARCH: historical
    validation additionally requires the protected holdout and >= min_clusters_validated."""
    min_c = cfg_stats["min_clusters_conclusive"]
    q_max = cfg_stats["fdr_q"]
    dn, dc = _get(dev, "net", "mean"), _get(dev, "net", "clusters") or 0
    if dc < min_c or dn is None:
        return "INCONCLUSIVE", f"only {dc} development clusters with fills (minimum {min_c})"
    if dn <= 0:
        hi = _get(dev, "net", "ci")[1]
        strength = "95% CI entirely below zero" if hi is not None and hi < 0 else "point estimate <= 0, CI includes zero"
        return "FAILED", f"development net per share {dn:+.4f} after costs ({strength})"
    if q_net_dev is None or not q_net_dev < q_max:
        return "INCONCLUSIVE", f"development net positive but BH q={q_net_dev if q_net_dev is None else round(q_net_dev, 3)} >= {q_max}"
    vc = _get(val, "net", "clusters") or 0
    if vc < 10:
        return "INCONCLUSIVE", f"passes development; only {vc} validation clusters with fills"
    vn, vg = _get(val, "net", "mean"), _get(val, "gross", "mean")
    if vn is None or vn <= 0 or vg is None or vg <= 0:
        return "FAILED", f"passes development, fails validation (net {vn}, gross {vg})"
    return "PROMISING_RESEARCH", "passes pre-registered development and validation rules"


def is_candidate(status: str) -> bool:
    return status == "PROMISING_RESEARCH"


def final_decision(statuses: list[str], any_predictive: bool, any_dev_economic: bool,
                   holdout_passed: bool) -> tuple[str, str]:
    """Classification A to E of the research brief."""
    if holdout_passed:
        return "D", "Historical evidence survives independent validation; prospective validation pending."
    if "PROMISING_RESEARCH" in statuses:
        return "C", "Promising simulated economic advantage, insufficient independent validation."
    if any_predictive:
        return "B", "Predictive relationships observed, but no credible economic advantage."
    return "A", "No credible informational advantage discovered with the available data."
