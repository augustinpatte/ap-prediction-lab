"""V2 orchestration: wallet, consistency, management, model and finalize steps.

Each step writes experiments/results/v2_<name>.json and appends its experiments to
experiments/results/registry.jsonl (campaign "V2"). Failures and under-powered cells are registered too."""
from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np
import polars as pl

from .config import Config
from .statistics.core import benjamini_hochberg
from .validation.runner import clean

SPLITS = ("development", "validation")
MIN_VALIDATION_CLUSTERS = 20


def save_family(cfg: Config, name: str, result: dict) -> None:
    out = cfg.path("experiments", "results")
    out.mkdir(parents=True, exist_ok=True)
    result = clean({**result, "run_id": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
                    "prereg_v2_hash": cfg.prereg_v2_hash, "seed": cfg.seed})
    (out / f"v2_{name}.json").write_text(json.dumps(result, indent=1))
    with (out / "registry.jsonl").open("a") as f:
        for r in result.get("records", []):
            f.write(json.dumps({"campaign": "V2", "run_id": result["run_id"], "prereg_v2_hash": result["prereg_v2_hash"],
                                "seed": result["seed"], "experiment_id": r["experiment_id"], "family": r["family"],
                                "hypothesis": r["hypothesis"], "params": r["params"], "status": r["status"],
                                "q": r.get("q"), "results": {s: {k: v for k, v in (c or {}).items() if k != "cost_grid"}
                                                              for s, c in r["results"].items()}}) + "\n")


def wallet_study(cfg: Config, B: int = 2000):
    from .validation.wallet_outcomes import load as load_outcomes
    from .wallets import study
    from .wallets.dataset_b import processed
    d = processed(cfg)
    feats = pl.read_parquet(d / "trades_features.parquet")
    outcomes = load_outcomes(cfg)
    splits = pl.read_parquet(d / "splits.parquet")
    st = study.WalletStudy(cfg, feats, outcomes, splits, B=B)
    res = st.run()
    res["wallet_skill_vs_accounting"] = study.wallet_skill_vs_accounting(st.f.filter(pl.col("split").is_in(list(SPLITS))), outcomes)
    save_family(cfg, "wallet", res)
    return st, res


def management(cfg: Config, st=None, B: int = 300):
    from .management import run as mrun
    from .portfolio import safeguards as sg
    res = mrun.run(cfg, st, B=B)
    e1 = mrun.build_e1(cfg, cfg.prereg_v2["costs_for_sensitivity"])
    out = {}
    for s in SPLITS:
        sig = sg.signals_from_positions(e1[s])
        if len(sig) < 50:
            continue
        configs = {"none": sg.Limits(),
                   "event_limit": sg.Limits(max_event_exposure=0.02),
                   "category_limit": sg.Limits(max_category_exposure=0.25),
                   "correlated_limit": sg.Limits(max_corr_exposure=0.10),
                   "quote_freshness": sg.Limits(max_quote_age_s=3600),
                   "complete_features": sg.Limits(require_complete_features=True),
                   "thin_activity": sg.Limits(min_activity=3.0),
                   "drawdown_halt": sg.Limits(max_drawdown_halt=0.05),
                   "all_safeguards": sg.Limits(max_event_exposure=0.02, max_category_exposure=0.25, max_corr_exposure=0.10,
                                               max_quote_age_s=3600, require_complete_features=True, min_activity=3.0,
                                               max_drawdown_halt=0.05)}
        out[s] = {"controlled_comparison": sg.compare(sig, configs, B=100, seed=5),
                  "stress": {n: {"none": sg.run(f(sig), configs["none"])["pnl"], "all_safeguards": sg.run(f(sig), configs["all_safeguards"])["pnl"],
                                 "max_drawdown_none": sg.run(f(sig), configs["none"])["max_drawdown"],
                                 "max_drawdown_all": sg.run(f(sig), configs["all_safeguards"])["max_drawdown"]}
                             for n, f in sg.STRESS.items()},
                  "n_signals": len(sig)}
    res["safeguards"] = out
    save_family(cfg, "management", res)
    return res


def consistency(cfg: Config, B: int = 1000):
    from .consistency.checks import Consistency
    res = Consistency(cfg, B).run()
    save_family(cfg, "consistency", res)
    return res


def models(cfg: Config, st, B: int = 1000):
    from .models_v2 import ablation
    from .priceset.build import processed_dir
    from .validation.wallet_outcomes import load as load_outcomes
    ma = pl.read_parquet(processed_dir(cfg) / "markets.parquet")
    res = ablation.run(cfg, st.f, ma, load_outcomes(cfg), st.th["size_z_p95"], B=B)
    save_family(cfg, "models", res)
    return res


def finalize(cfg: Config) -> dict:
    """LEGACY V2 rule, kept so the published V2 numbers reproduce. It drops out-of-sample comparisons (C5) and
    decides validation eligibility from development (audit defects A and E). Use appl.v3.corrections.run for the
    corrected correction families.

    Global Benjamini-Hochberg across EVERY registered V2 experiment (per split), candidate list, holdout status."""
    d = cfg.path("experiments", "results")
    recs = []
    for f in sorted(d.glob("v2_*.json")):
        if f.name in ("v2_final.json",):
            continue
        data = json.loads(f.read_text())
        for r in data.get("records", []):
            recs.append(r)
    out = {"n_registered": len(recs), "families": {}, "global_bh": {}, "hard_cap": cfg.prereg_v2["experiment_families"]["total_hard_cap"]}
    for r in recs:
        fam = out["families"].setdefault(r["family"], {"registered": 0, "executed": 0, "insufficient": 0})
        fam["registered"] += 1
        fam["executed" if r["status"] == "executed" else "insufficient"] += 1
    assert len(recs) <= out["hard_cap"], "more experiments than the pre-registered hard cap"
    for s in SPLITS:
        ids, ps = [], []
        for r in recs:
            res = r["results"].get(s) or {}
            p = res.get("diff_p")
            # amendment V2-A5: a split enters the correction only with enough clusters IN THAT SPLIT
            need = r["min_clusters"] if s == "development" else min(r["min_clusters"], MIN_VALIDATION_CLUSTERS)
            if r["status"] == "executed" and p is not None and np.isfinite(p) and (res.get("diff_n_clusters") or 0) >= need:
                ids.append(r["experiment_id"]), ps.append(p)
        q = dict(zip(ids, benjamini_hochberg(np.array(ps)).tolist())) if ps else {}
        hits = sorted((v, k) for k, v in q.items() if v < cfg.prereg_v2["multiple_testing"]["fdr_q"])
        out["global_bh"][s] = {"n_tests": len(ps), "n_q_below_0.10": len(hits),
                               "smallest_q": [{"id": k, "q": v} for v, k in sorted((v, k) for k, v in q.items())[:10]],
                               "raw_p_below_0.05": int(sum(p < 0.05 for p in ps)),
                               "expected_raw_p_below_0.05_if_all_null": round(0.05 * len(ps), 1)}
        out["global_bh"][s]["q_by_id"] = q
    cal = json.loads((d / "v2_calibration.json").read_text()) if (d / "v2_calibration.json").exists() else {}
    cands = cal.get("frozen_candidates_passing_both", [])
    out["calibration_candidates_passing_dev_and_validation"] = cands
    # global requirement: the candidate must also hold under the GLOBAL q, not only the calibration-family q
    qdev = out["global_bh"]["development"]["q_by_id"]
    out["candidates_after_global_correction"] = [c for c in cands if qdev.get(c["experiment_id"], 1) < cfg.prereg_v2["multiple_testing"]["fdr_q"]]
    out["holdout"] = {"opened": False,
                      "status": ("SEALED: no candidate passed development, validation and global correction"
                                 if not out["candidates_after_global_correction"] else "ELIGIBLE: freeze candidates, then open once"),
                      "final_period": cfg.prereg_v2["splits_A"]["final"]}
    out = clean(out)
    (d / "v2_final.json").write_text(json.dumps(out, indent=1))
    with (d / "registry.jsonl").open("a") as f:      # audit line: the global q-values live in v2_final.json
        f.write(json.dumps({"campaign": "V2", "kind": "finalize", "run_id": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()),
                            "prereg_v2_hash": cfg.prereg_v2_hash, "n_registered": out["n_registered"],
                            "global_bh": {s: {k: v for k, v in out["global_bh"][s].items() if k != "q_by_id"} for s in SPLITS},
                            "holdout": out["holdout"]}) + "\n")
    return out
