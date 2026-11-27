"""V3 correction of independent-audit defects A and E in the V2 multiple-testing bookkeeping.

Defect A: the 28 C5 recalibration models are fitted on development and evaluated on validation. They have no
development result BY DESIGN, but the generic registration rule marked every experiment "insufficient" when the
development cluster count was below the minimum, so they were dropped from every correction family.
Defect E: eligibility was decided once, from development, and then reused for validation. Each evaluated split
must be judged on its own cluster count.

The original V2 files are never modified. This module reads them, recomputes, and writes
experiments/results/v3_corrections.json next to them. It is a bookkeeping repair on the SAME data, not a new
independent validation: nothing in it can create evidence.
"""
from __future__ import annotations

import json
import time

import numpy as np

from ..config import Config
from ..statistics.core import benjamini_hochberg
from ..validation.runner import clean

SPLITS = ("development", "validation")
MIN_VALIDATION_CLUSTERS = 20


def evaluation_mode(rec: dict) -> str:
    """'out_of_sample' when the model is fitted on development and evaluated on validation only."""
    p = rec.get("params") or {}
    res = rec.get("results") or {}
    if p.get("fit_on") == "development" and p.get("evaluated_on") == "validation":
        return "out_of_sample"
    if not res.get("development"):        # validation-only comparison (e.g. the F ablations): same situation
        return "out_of_sample"
    return "in_sample_cells"


def split_eligible(rec: dict, split: str) -> bool:
    """A test enters the correction family of `split` when THAT split has a finite p-value and enough clusters."""
    res = (rec.get("results") or {}).get(split) or {}
    p = res.get("diff_p")
    if p is None or not np.isfinite(p):
        return False
    need = rec["min_clusters"] if split == "development" else min(rec["min_clusters"], MIN_VALIDATION_CLUSTERS)
    if evaluation_mode(rec) == "out_of_sample" and split == "development":
        return False             # no development evaluation exists by design
    return (res.get("diff_n_clusters") or 0) >= need


def load_records(cfg: Config) -> list[dict]:
    d = cfg.path("experiments", "results")
    recs = []
    for f in sorted(d.glob("v2_*.json")):
        if f.name in ("v2_final.json",):
            continue
        recs += json.loads(f.read_text()).get("records", [])
    return recs


def global_bh(recs: list[dict], fdr_q: float, rule: str) -> dict:
    """rule: 'original' (V2 as published), 'family_a_only' (C5 repaired, rest unchanged), 'per_split' (A and E)."""
    out = {}
    for s in SPLITS:
        ids, ps = [], []
        for r in recs:
            res = (r.get("results") or {}).get(s) or {}
            p = res.get("diff_p")
            if rule == "original":
                need = r["min_clusters"] if s == "development" else min(r["min_clusters"], MIN_VALIDATION_CLUSTERS)
                ok = (r["status"] == "executed" and p is not None and np.isfinite(p)
                      and (res.get("diff_n_clusters") or 0) >= need)
            elif rule == "family_a_only":
                if evaluation_mode(r) == "out_of_sample":
                    ok = split_eligible(r, s)
                else:
                    need = r["min_clusters"] if s == "development" else min(r["min_clusters"], MIN_VALIDATION_CLUSTERS)
                    ok = (r["status"] == "executed" and p is not None and np.isfinite(p)
                          and (res.get("diff_n_clusters") or 0) >= need)
            else:
                ok = split_eligible(r, s)
            if ok:
                ids.append(r["experiment_id"]), ps.append(p)
        q = dict(zip(ids, benjamini_hochberg(np.array(ps)).tolist())) if ps else {}
        out[s] = {"n_tests": len(ps), "n_q_below_threshold": int(sum(v < fdr_q for v in q.values())),
                  "raw_p_below_0.05": int(sum(p < 0.05 for p in ps)),
                  "expected_raw_p_below_0.05_if_all_null": round(0.05 * len(ps), 1), "q_by_id": q}
    return out


def run(cfg: Config) -> dict:
    recs = load_records(cfg)
    fdr = cfg.prereg_v2["multiple_testing"]["fdr_q"]
    rules = {r: global_bh(recs, fdr, r) for r in ("original", "family_a_only", "per_split")}
    c5 = [r for r in recs if r["family"] == "C5_models"]
    c5_rows = []
    for r in c5:
        row = {"id": r["experiment_id"], "mode": evaluation_mode(r), "original_status": r["status"],
               "validation_clusters": r["results"]["validation"]["diff_n_clusters"],
               "brier_diff": r["results"]["validation"]["diff_est"], "raw_p": r["results"]["validation"]["diff_p"],
               "corrected_status": "executed" if split_eligible(r, "validation") else "insufficient_clusters"}
        for k in ("family_a_only", "per_split"):
            row[f"q_{k}"] = rules[k]["validation"]["q_by_id"].get(r["experiment_id"])
        c5_rows.append(row)
    # entering/leaving the q < threshold set, per split
    changes = {}
    for s in SPLITS:
        o = {k for k, v in rules["original"][s]["q_by_id"].items() if v < fdr}
        for k in ("family_a_only", "per_split"):
            n = {i for i, v in rules[k][s]["q_by_id"].items() if v < fdr}
            changes[f"{s}|{k}"] = {"entered": sorted(n - o), "left": sorted(o - n)}
    best_c5 = sorted((r for r in c5_rows if r["q_per_split"] is not None), key=lambda r: r["q_per_split"])[:5]
    out = {"kind": "v3_correction_A_E", "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "baseline_commit": "f8a5cbc44d462faf432b04b3dbe92fd86497c2e8", "fdr_q": fdr,
           "is_independent_validation": False,
           "statement": ("Bookkeeping repair on the same V2 data. The C5 comparisons are evaluated out of sample on the "
                         "V2 validation split. Validation was already seen in V2, so this is NOT new independent evidence."),
           "rules": {k: {s: {kk: vv for kk, vv in v[s].items() if kk != "q_by_id"} for s in SPLITS} for k, v in rules.items()},
           "q_by_id": {k: {s: v[s]["q_by_id"] for s in SPLITS} for k, v in rules.items() if k != "original"},
           "c5_models": c5_rows, "membership_changes": changes, "strongest_c5_after_correction": best_c5,
           "conclusion_changed": any(len(v["entered"]) or len(v["left"]) for v in changes.values())}
    out = clean(out)
    d = cfg.path("experiments", "results")
    (d / "v3_corrections.json").write_text(json.dumps(out, indent=1))
    with (d / "registry.jsonl").open("a") as f:
        f.write(json.dumps({"campaign": "V3", "kind": "correction_A_E", "created": out["created"],
                            "rules": out["rules"], "membership_changes": changes,
                            "is_independent_validation": False}) + "\n")
    return out
