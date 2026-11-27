"""General candidate lifecycle (audit defect B).

V2 selected candidates from C1 calibration cells only. V3 separates four kinds of object, because they answer
different questions and must not be mixed:

  PREDICTIVE            claims p_hat differs from the market price. Can become an economic candidate only after
                        an entry-price rule and execution evidence exist. Statistical significance alone is
                        never "profit".
  EXECUTABLE_ECONOMIC   a complete entry rule (signal, price ceiling, execution assumptions) with a net P&L
                        estimate on its own selected positions.
  MANAGEMENT_POLICY     how to treat an existing position. Never a candidate by itself: it is evaluated on the
                        positions of ONE frozen entry rule, against hold-to-settlement.
  THEORETICAL_IDENTITY  a payoff identity (for example complete-set sums). Not a strategy without synchronized
                        executable quotes and quantities.

Lifecycle: REGISTERED -> DEVELOPMENT_PASS -> VALIDATION_PASS -> FROZEN -> FINAL_EVALUATED.
This module only decides the first three, from registered results. Freezing and the holdout are in
validation/splits.py and stay a manual, ledgered step.
"""
from __future__ import annotations

import numpy as np

PREDICTIVE, EXECUTABLE, MANAGEMENT, THEORETICAL = "predictive", "executable_economic", "management_policy", "theoretical_identity"

FAMILY_KIND = {
    "C1_cells": PREDICTIVE, "C2_category": PREDICTIVE, "C3_drift": PREDICTIVE, "C4_regimes": PREDICTIVE,
    "C5_models": PREDICTIVE, "W_wallet": PREDICTIVE, "R_interaction": PREDICTIVE, "F_models": PREDICTIVE,
    "P_management": MANAGEMENT, "K_consistency": THEORETICAL,
}


def kind_of(family: str) -> str:
    """Unknown families default to PREDICTIVE (the least permissive kind that can still be screened), but only
    through this explicit function so that a new family is a visible decision, not a silent inclusion."""
    return FAMILY_KIND.get(family, PREDICTIVE)


def _net(res: dict) -> float | None:
    """Best available net-of-cost point estimate in a split result, None if the family has none."""
    for key in ("net_buy", "net_complement", "edge_net"):
        v = res.get(key)
        if isinstance(v, dict) and v.get("est") is not None and np.isfinite(v["est"]):
            return float(v["est"])
    return None


def screen(records: list[dict], q_by_split: dict[str, dict[str, float]], fdr_q: float,
           min_val_clusters: int = 20, min_dev_clusters: int = 30) -> list[dict]:
    """One row per record that is allowed to be a candidate. Management policies and theoretical identities are
    returned with kind and `eligible=False` so the report can list them, but they are never promoted."""
    from .corrections import evaluation_mode
    rows = []
    for r in records:
        kind = kind_of(r["family"])
        res = r.get("results") or {}
        dev, val = res.get("development") or {}, res.get("validation") or {}
        mode = evaluation_mode(r)
        q_dev = q_by_split.get("development", {}).get(r["experiment_id"])
        q_val = q_by_split.get("validation", {}).get(r["experiment_id"])
        reasons: list[str] = []
        if kind in (MANAGEMENT, THEORETICAL):
            reasons.append("management policies are evaluated on frozen entry positions only" if kind == MANAGEMENT
                           else "a payoff identity needs synchronized executable quotes before it is a strategy")
            rows.append({"experiment_id": r["experiment_id"], "family": r["family"], "kind": kind, "eligible": False,
                         "stage": "REGISTERED", "reasons": reasons})
            continue
        if mode == "in_sample_cells":
            dev_ok = (q_dev is not None and q_dev < fdr_q and (dev.get("diff_n_clusters") or 0) >= min_dev_clusters)
            if not dev_ok:
                reasons.append("development: q not below threshold or too few clusters")
            sign_ok = (np.isfinite(val.get("diff_est") or np.nan) and np.isfinite(dev.get("diff_est") or np.nan)
                       and np.sign(val["diff_est"]) == np.sign(dev["diff_est"]))
        else:
            dev_ok = True                     # nothing fitted-and-tested on development by design
            sign_ok = np.isfinite(val.get("diff_est") or np.nan) and val["diff_est"] < 0 if val.get("lower_is_better") else True
        val_ok = (q_val is not None and q_val < fdr_q and (val.get("diff_n_clusters") or 0) >= min_val_clusters and bool(sign_ok))
        if not val_ok:
            reasons.append("validation: q not below threshold, wrong sign or too few clusters")
        stage = "VALIDATION_PASS" if dev_ok and val_ok else ("DEVELOPMENT_PASS" if dev_ok and mode == "in_sample_cells" else "REGISTERED")
        net_d, net_v = _net(dev), _net(val)
        economic = bool(net_v is not None and net_v > 0 and (mode == "out_of_sample" or (net_d or 0) > 0))
        if stage == "VALIDATION_PASS" and not economic:
            reasons.append("predictive only: no positive net-of-cost estimate with an entry-price rule and execution evidence")
        rows.append({"experiment_id": r["experiment_id"], "family": r["family"], "kind": kind, "mode": mode,
                     "eligible": stage == "VALIDATION_PASS", "stage": stage, "q_dev": q_dev, "q_val": q_val,
                     "net_dev": net_d, "net_val": net_v,
                     "promotable_to_economic": bool(stage == "VALIDATION_PASS" and economic), "reasons": reasons})
    return rows
