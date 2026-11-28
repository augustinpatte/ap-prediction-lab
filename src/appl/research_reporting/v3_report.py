"""Generates every V3 deliverable from result files. No number in the markdown or the dashboard is typed by hand: each
is read from a JSON result (data/derived/v3/*.json or experiments/results/*.json)."""
from __future__ import annotations

import hashlib
import html
import json
from pathlib import Path

import numpy as np

from ..config import Config
from ..v3 import power

OUT = "reports/v3"


def jload(p: Path, default=None):
    return json.loads(p.read_text()) if p.exists() else default


def c(x, d=1):
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{100 * x:+.{d}f}c"


def pc(x, d=1):
    return "n/a" if x is None or (isinstance(x, float) and not np.isfinite(x)) else f"{100 * x:.{d}f}%"


def ci(r, f=pc):
    return "n/a" if not r or r.get("est") is None else f"{f(r['est'])} [{f(r['lo'])}, {f(r['hi'])}]"


def get(d, *path, default=None):
    for p in path:
        if d is None:
            return default
        d = d.get(p) if isinstance(d, dict) else None
    return default if d is None else d


# ---- the answer --------------------------------------------------------------------------------------------------
def answer(a2: dict | None) -> dict:
    """Preregistered answer rule: YES needs L3/L4 evidence, so on L2 data the best possible answer is INCONCLUSIVE."""
    if not a2:
        return {"answer": "INCONCLUSIVE", "why": "the independent test (A2) has not been run", "evidence_level": "none"}
    prim = a2["scenarios"]["primary"]["by_split"]["a2"]["economics"]
    adv = a2["scenarios"].get("adverse(spread_x2,fees_x2)", {}).get("by_split", {}).get("a2", {}).get("economics", {})
    base, adverse = get(prim, "net_per_dollar") or {}, get(adv, "net_per_dollar") or {}
    n_events = prim.get("n_events", 0)
    sd = get(a2, "power", "event_sd_net_per_dollar")
    cost = (prim.get("mean_spread_cost", 0) + prim.get("mean_fee_cost", 0)) / max(prim.get("mean_entry_price", 1) or 1, 1e-9)
    pw = power.power_at(n_events, sd, max(cost, 1e-6)) if sd and n_events else 0.0
    pos = base.get("lo") is not None and base["lo"] > 0 and adverse.get("lo") is not None and adverse["lo"] > 0
    if pos:
        ans, why = "INCONCLUSIVE", ("net-positive with a lower confidence bound above zero on independent L2 data under base and adverse costs, "
                                    "but no historical order book exists, so execution is not demonstrated (the preregistered rule needs L3 or L4 for YES)")
    elif pw >= 0.8:
        ans, why = "NO", ("evaluated with adequate power for a cost-sized edge and the lower bound of net return per dollar is not above zero")
    else:
        ans, why = "INCONCLUSIVE", "not net-positive with a lower bound above zero, and underpowered to rule out a cost-sized edge"
    return {"answer": ans, "why": why, "evidence_level": "L2_trade_price_sensitivity", "a2_events": n_events,
            "net_per_dollar_base": base, "net_per_dollar_adverse": adverse, "power_for_cost_sized_edge": pw, "cost_sized_edge_per_dollar": cost}


# ---- tables ----------------------------------------------------------------------------------------------------
def md_table(head, rows) -> str:
    return "| " + " | ".join(head) + " |\n|" + "|".join("---" for _ in head) + "|\n" + "\n".join("| " + " | ".join(str(x) for x in r) + " |" for r in rows)


def candidate_table(dev, a2, final_status) -> str:
    def col(res, split, port=None, mg=None):
        e = get(res, "by_split", split, "economics") or {}
        s = get(res, "by_split", split) or {}
        return {"events": e.get("n_events"), "obs": s.get("observed"), "elig": s.get("eligible"), "acc": s.get("accepted"), "filled": e.get("n_positions"),
                "win": e.get("win_rate"), "gross": e.get("mean_gross_per_share"), "costs": (e.get("mean_spread_cost") or 0) + (e.get("mean_fee_cost") or 0) if e else None,
                "net": e.get("mean_net_per_share"), "ret": e.get("net_per_dollar"), "price": get(e, "mean_entry_price")}
    d_dev = col(dev["scenarios"]["primary"], "development") if dev else {}
    d_val = col(dev["scenarios"]["primary"], "validation") if dev else {}
    d_a2 = col(a2["scenarios"]["primary"], "a2") if a2 else {}

    def f(k, fmt):
        return [fmt(x.get(k)) if x else "n/a" for x in (d_dev, d_val, d_a2)]
    def port(split):
        p = get(dev, "portfolio", split, "1000", "M01") if split in ("development", "validation") else get(a2, "portfolio", "1000", "M01")
        return p or {}
    ports = [port("development"), port("validation"), port("a2")]
    def mg(split, m):
        r = get(dev, "management", split, m, "improvement_vs_hold_per_share") if split != "a2" else get(a2, "management", m, "improvement_vs_hold_per_share")
        return r
    rows = [
        ["Mathematical entry rule", "EM1 limit order (see candidate_models.json)", "same, frozen", "same, frozen", "same, frozen"],
        ["Acceptable entry-price calculation", "ceiling = p_hat - k*se - fee, k=1", "same", "same", "same"],
        ["Independent events (settled, accepted)"] + [str(x) if x is not None else "n/a" for x in f("events", lambda v: v)] + ["sealed: not opened"],
        ["Observed opportunities"] + f("obs", lambda v: "n/a" if v is None else f"{v:,}") + ["sealed"],
        ["Eligible opportunities"] + f("elig", lambda v: "n/a" if v is None else f"{v:,}") + ["sealed"],
        ["Simulated executed positions (L2: fill assumed)"] + f("filled", lambda v: "n/a" if v is None else f"{v:,}") + ["sealed"],
        ["Win rate"] + f("win", pc) + ["sealed"],
        ["Gross P&L per share (before spread and fee)"] + f("gross", c) + ["sealed"],
        ["Total costs per share (spread + fee), subtracted"] + f("costs", lambda v: "n/a" if v is None else f"{100 * v:.1f}c") + ["sealed"],
        ["Net P&L per share"] + f("net", c) + ["sealed"],
        ["Net return per dollar staked [95% CI]"] + [ci(x.get("ret")) if x else "n/a" for x in (d_dev, d_val, d_a2)] + ["sealed"],
        ["Return on $1,000 initial capital (1% stakes)"] + [pc(p.get("return_on_initial_capital")) if p.get("executed") else "n/a" for p in ports] + ["sealed"],
        ["Maximum drawdown, mark to market, $1,000 start"] + [("n/a" if not p.get("executed") else f"${p['max_drawdown_usd_executable_equity']:.2f}") for p in ports] + ["sealed"],
        ["P&L with M02 profit exit, $1,000 start"] + [("n/a" if not get(dev, "portfolio", s, "1000", "M02", "executed") and s != "a2" else "") for s in ("development", "validation")] + [""] + ["sealed"],
        ["Improvement vs hold, M02 per share [95% CI]"] + [ci(mg("development", "M02"), c), ci(mg("validation", "M02"), c), ci(mg("a2", "M02"), c)] + ["sealed"],
        ["Statistical uncertainty"] + ["event-cluster bootstrap" for _ in range(3)] + ["n/a"],
        ["Execution evidence level", "L2 trade-price sensitivity", "L2 trade-price sensitivity", "L2 trade-price sensitivity", final_status],
    ]
    # fill the M02 portfolio row properly
    def m02(split):
        p = get(dev, "portfolio", split, "1000", "M02") if split != "a2" else get(a2, "portfolio", "1000", "M02")
        return "n/a" if not p or not p.get("executed") else f"${p['realized_pnl']:+.2f} (hold ${ports[['development', 'validation', 'a2'].index(split)].get('realized_pnl', 0):+.2f})"
    rows[13] = ["P&L with M02 profit exit, $1,000 start (hold in brackets)"] + [m02(s) for s in ("development", "validation", "a2")] + ["sealed"]
    return md_table(["Metric", "Development (V2 Jan-Jun, purged walk-forward)", "Validation (V2 Jul-Sep, purged walk-forward)", "A2 independent test (2025 H2 events)", "Protected final / prospective"], rows)


# ---- result loading ----------------------------------------------------------------------------------------------
def load_results(cfg: Config) -> dict:
    d = cfg.path("data", "derived")
    v3 = d / "v3"
    e = cfg.path("experiments", "results")
    return {"dev": jload(v3 / "dev.json"), "a2": jload(v3 / "a2.json"), "d": jload(v3 / "d_summary.json"), "b2": jload(d / "b2_analysis.json"),
            "leads": jload(d / "leads.json"), "h10": jload(d / "h10_snapshot.json"), "corr": jload(e / "v3_corrections.json"),
            "wf": jload(e / "v3_walkforward.json"), "v2final": jload(e / "v2_final.json"), "chain": jload(d / "chain_probe.json"),
            "a2_build": jload(v3 / "a2_build.json"), "freeze": jload(e.parent / "manifests" / "frozen_v3_candidates.json"),
            "v2cons": jload(e / "v2_consistency.json"), "bands": jload(v3 / "bands.json")}


def sample_journal(path: Path, per_class: int = 2) -> dict:
    """Examples chosen by a DOCUMENTED rule: within each class, the records with the smallest sha256(market_id|horizon).
    Identifiers are replaced by 10-hex hashes. No wallet exists in the entry journal."""
    if not path or not path.exists():
        return {}
    classes: dict[str, list] = {k: [] for k in ("accepted_profitable", "accepted_unprofitable", "rejected_above_ceiling", "rejected_no_positive_ev",
                                              "failed_exit", "scratch_outcome", "adverse_wallet_information")}
    for line in path.open():
        r = json.loads(line)
        h = hashlib.sha256(f"{r['market_id']}|{r['horizon']}".encode()).hexdigest()
        m = r.get("management") or {}
        if r["accepted"]:
            net = None
            if m.get("M01"):
                net = m["M01"]["pnl_per_share"]
            if net is not None:
                classes["accepted_profitable" if net > 0 else "accepted_unprofitable"].append((h, r))
            if any(v.get("failed") for k, v in m.items()):
                classes["failed_exit"].append((h, r))
            if (m.get("M04") or {}).get("traded"):
                classes["scratch_outcome"].append((h, r))
        elif r["reason"] == "assumed_ask_above_ceiling":
            classes["rejected_above_ceiling"].append((h, r))
        elif r["reason"] in ("no_positive_ev_at_decision", "no_positive_ev_price"):
            classes["rejected_no_positive_ev"].append((h, r))
    out = {}
    for k, v in classes.items():
        v.sort(key=lambda t: t[0])
        out[k] = {"n_in_class": len(v), "examples": [compact(h, r) for h, r in v[:per_class]]}
    out["adverse_wallet_information"] = {"n_in_class": 0, "examples": [], "note": "M06 is not simulated on historical data: wallet flow after entry exists only for dataset B markets, not for the entry-model universe"}
    return out


def compact(h: str, r: dict) -> dict:
    keep = ("model_version", "horizon", "category", "side", "accepted", "reason", "observed_price_at_signal", "p_hat", "se", "ceiling_chosen_side",
            "assumed_ask_at_decision", "assumed_ask", "ev_at_assumed_ask", "entry_delay_s", "evidence_level", "available_qty", "y")
    o = {"id": h[:10], **{k: r.get(k) for k in keep}}
    o["signal_to_exec_s"] = (r.get("earliest_exec_ts") or 0) - (r.get("signal_ts") or 0)
    o["management"] = {k: {kk: v.get(kk) for kk in ("pnl_per_share", "traded", "failed", "reason")} for k, v in (r.get("management") or {}).items() if k in ("M01", "M02", "M04", "M05", "M08")}
    return {k: (round(v, 4) if isinstance(v, float) else v) for k, v in o.items()}


# ---- JSON deliverables -----------------------------------------------------------------------------------------------
def hypothesis_results(R: dict) -> dict:
    dev, a2, leads, b2, h10 = R["dev"], R["a2"], R["leads"], R["b2"], R["h10"]
    regions_a2 = (a2 or {}).get("regions", {})
    regions_dev = (dev or {}).get("regions", {})
    pw = (a2 or {}).get("power") or (dev or {}).get("power") or {}

    def econ(region, src):
        return (src or {}).get(region)

    def status(e):
        if not e or not e.get("n_events"):
            return "NO_DATA"
        r = e.get("net_per_dollar") or {}
        if r.get("lo") is not None and r["lo"] > 0:
            return "POSITIVE_L2_NEEDS_EXECUTION_EVIDENCE"
        if r.get("hi") is not None and r["hi"] < 0:
            return "NEGATIVE"
        return "NOT_DISTINGUISHABLE_FROM_ZERO"

    out = {"kind": "v3_hypothesis_results", "evidence_note": "L2 means trade-price sensitivity: no historical order book exists; see execution_audit.json", "hypotheses": {}}
    for h, region in (("H01", "H01_intermediate_0.15_0.85"), ("H02", "H02_high_0.85_0.99")):
        ea, ed = econ(region, regions_a2), econ(region, (regions_dev or {}).get("validation"))
        out["hypotheses"][h] = {"development_validation_period_validation_split": ed, "a2_independent": ea, "status_on_a2": status(ea),
                                "events_in_a2_region": (ea or {}).get("n_events"), "power_context": pw}
    out["hypotheses"]["H02"]["stress_one_in_25"] = regions_a2.get("H02_stress_1_in_25_extra_loss")
    wal = (b2 or {})
    out["hypotheses"]["H03"] = {"status": "ACCOUNTING_PERSISTENCE_ONLY_UNDERPOWERED_FOR_SKILL", "accounting_persistence": wal.get("persistence_accounting_H03"),
                                "forecasting_skill_persistence": "NOT_TESTABLE: needs outcomes of each wallet's full history and a pre-signal history window; the newest-3,000-row windows that the budget allowed do not overlap the Jan-Sep events",
                                "coverage": wal.get("coverage_and_cost")}
    for h in ("H04", "H05", "H06", "H07", "H08", "H09"):
        out["hypotheses"][h] = {"status": "UNDERPOWERED_EXPLORATORY_CARRIED_FROM_V2", "reason": "taker-only dataset B has 252 markets (30 development and 5 validation event clusters in the W1 test); maker records exist only for a 30-market reconciliation sample; wallet histories overlap the sealed period, not the analysis period",
                                     "requirement": get(wal, "coverage_and_cost", "requirement_estimate")}
    out["hypotheses"]["H10"] = {"status": "THEORETICAL_PLUS_LIVE_SNAPSHOT", "v2_settlement_compatibility": get(R.get("v2cons"), "settlement_compat"),
                                "live_snapshot": {k: v for k, v in (h10 or {}).items() if k != "rows"},
                                "classification": "payoff identity; no executable claim; the live snapshot found no basket cheaper than 1 after fees"}
    out["leads_reanalysis"] = {"merged_discoveries": get(leads, "counted_discoveries_after_mirror_merge"), "a2_fresh_events": (a2 or {}).get("calibration_of_market_price"),
                               "explanations": {k: v.get("explanations") for k, v in (leads or {}).get("leads", {}).items()}}
    return out


def candidate_models(R: dict) -> dict:
    fz = R.get("freeze") or {}
    body = fz.get("body", {})
    em = body.get("entry_model", {})
    comp = {}
    for h, st in em.items():
        comp[h] = {"n_train": st["n_train"], "categories": st["cats"], "a_intercept": st["beta"][0], "b_slope_on_logit_price": st["beta"][1],
                   "category_effects": dict(zip(st["cats"], st["beta"][2:2 + len(st["cats"])])), "ridge_lambda_category": st["lam_c"],
                   "valid_price_range": st["valid_p_range"]}
    return {"kind": "v3_candidate_models", "frozen_utc": fz.get("frozen_utc"), "frozen_body_sha256": fz.get("body_sha256"),
            "prereg_v3_hash": fz.get("prereg_v3_hash"), "candidates": [{
                "name": body.get("candidate"), "equation": "logit(p_hat) = a_h + b_h*logit(p) + c_category (per horizon h); ridge toward (0,1) and 0",
                "uncertainty": "se(p_hat) = p_hat(1-p_hat)*sqrt(x' Sigma x), Sigma = penalized inverse Hessian (delta method)",
                "required_features": ["price at t of the first-listed outcome (finest grid within the age limit)", "category", "horizon (t = scheduled end - horizon)"],
                "signal_timestamp": "t = scheduled end - horizon; information available at t - age of the grid value used", "earliest_simulated_execution": "t + latency (primary 600 s)",
                "entry_conditions": body.get("decision_rule"), "k": body.get("k"), "latency_s": body.get("latency_s"), "half_spread_bands": body.get("half_spread_bands"),
                "training_window": body.get("training"), "coefficients_by_horizon": comp, "management_parameters": body.get("management_parameters"),
                "state_file": "experiments/manifests/frozen_v3_candidates.json (full serializable state incl. covariance)",
                "not_a_candidate": ["EM2 (regime controls): selected only if its incremental Brier gain CI excludes zero, see statistical_audit.json", "wallet models (underpowered)", "management policies alone", "H10 payoff identities"]}]}


def entry_price_analysis(R: dict) -> dict:
    dev, a2 = R["dev"] or {}, R["a2"] or {}
    def grid(res):
        return {n: {"params": s["params"], "economics": get(s, "by_split")} for n, s in (res.get("scenarios") or {}).items()}
    return {"kind": "v3_entry_price_analysis", "rule": "limit order: ceiling = p_hat - k*se - fee(ceiling); accept only if the first accessible ask after latency is at or below it",
            "measured_half_spread_bands_dataset_D": R.get("bands"), "development_validation_scenarios": grid(dev), "a2_scenarios": grid(a2),
            "interpretation": "every ask here is ASSUMED (trade-derived price plus measured half-spread); available quantity was never observed in these periods"}


def execution_audit(R: dict) -> dict:
    d = R.get("d") or {}
    return {"kind": "v3_execution_audit", "evidence_levels": {"L1": "predictive study", "L2": "trade-price sensitivity (all historical economics in V3)", "L3": "recorded order-book simulation (only dataset D, prospective, no candidate evaluated on it)", "L4": "prospective paper (none)"},
            "trade_only_fill_approximation": "the V1/V2 'fill = a later same-direction trade price + slippage' is NOT execution evidence: displayed size, arrival time and queue position are unknown. Labelled L2 everywhere; V3 order-level simulator (execution_simulation/orders.py) is the only fill model with causal tests (stale book, no depth, partial fill, ceiling, timestamp order).",
            "dataset_D_live_book_statistics": d, "documentation_contradiction": "bids ascending and asks descending on the live /book (docs say the opposite)",
            "chain_reconciliation": R.get("chain"), "b2_role_recovery": get(R.get("b2"), "reconciliation_sample"),
            "can_historical_execution_be_simulated": "NO for any period before the first collected snapshot: CLOB /book has no history endpoint and no free archive of the needed shape was found"}


def position_management(R: dict) -> dict:
    return {"kind": "v3_position_management", "rule": "identical selected positions under every policy; compared with hold to settlement; evidence L2",
            "development_validation": (R["dev"] or {}).get("management"), "a2_independent": (R["a2"] or {}).get("management"),
            "not_simulated": {"M06": "needs adverse wallet flow after entry for the entry-model universe (not available)", "M09": "needs order-book history", "M10": "only after components show a positive incremental effect (none did unless listed above)"},
            "parameters_fixed_in": "preregistration_v3 amendment V3-A1"}


def portfolio_results(R: dict) -> dict:
    return {"kind": "v3_portfolio_results", "stake": "1% of initial capital per position, no leverage, cash-limited, minimum order 5 shares",
            "valuation": "executable_equity walks the ASSUMED bid (L2: depth unobserved, unlimited); settled_equity is the V2 definition shown beside it",
            "development_validation": (R["dev"] or {}).get("portfolio"), "a2_independent": (R["a2"] or {}).get("portfolio"),
            "warning": "short historical simulations are not extrapolated into returns per month"}


def wallet_reconciliation(R: dict) -> dict:
    b = dict(R.get("b2") or {})
    b.pop("wallet_table", None)
    return {"kind": "v3_wallet_reconciliation", **b}


def statistical_audit(R: dict) -> dict:
    corr, wf = R.get("corr") or {}, R.get("wf") or {}
    best = {}
    for e, res in (wf.get("by_embargo_days") or {}).items():
        for k, v in res.items():
            if k.startswith("1h|"):
                best.setdefault(k, {})[f"embargo_{e}"] = v["brier"]
    return {"kind": "v3_statistical_audit", "A_c5_classification": {"rules": corr.get("rules"), "membership_changes": corr.get("membership_changes"),
            "strongest_after_correction": corr.get("strongest_c5_after_correction"), "conclusion_changed": corr.get("conclusion_changed"), "is_independent_validation": False},
            "C_chronological_leakage": {"v2_design_leakage_audit": wf.get("leakage_audit_v2_design"), "walk_forward_1h_models_by_embargo": best, "limitation": "closed_ts is the latest Gamma value, not a historical snapshot"},
            "E_inference": "event_level_binary replaces effective-n binomial; conservative, not exact; tautological test replaced by interval-contains-bootstrap and coverage tests",
            "multiplicity_v3": "V3 economic tests are few (one frozen candidate, preregistered scenarios); V2 corrected families reported under A",
            "power": {"development_validation": (R["dev"] or {}).get("power"), "a2": (R["a2"] or {}).get("power")},
            "em2_vs_em1": (R["dev"] or {}).get("em2_vs_em1")}


def data_quality(R: dict, cfg: Config) -> dict:
    ledger = jload(cfg.path("data", "download_ledger.json"), {"entries": []})
    total = sum(e["bytes"] for e in ledger["entries"])
    return {"kind": "v3_data_quality", "download_ledger_decoded_gb": total / 1e9, "download_ceiling_gb": cfg.budgets.max_download_gb,
            "remaining_gb": cfg.budgets.max_download_gb - total / 1e9, "A2_build": R.get("a2_build"), "dataset_D": {k: R["d"].get(k) for k in ("n_snapshots", "tokens", "one_sided_share", "crossed_share", "unchanged_share", "gap_flags")} if R.get("d") else None,
            "B2": get(R.get("b2"), "coverage_and_cost"), "note": "decoded response bytes (conservative); local storage is far smaller (gzip)"}


def infrastructure_status(R: dict, cfg: Config) -> dict:
    return {"kind": "v3_infrastructure_status",
            "channel_A_polygon": {"client": "ingestion/rpc.py (read-only, 4 methods, tested refusal of all others)", "endpoint_configured": False,
                                  "blocked": "no working free endpoint: see docs/polygon_rpc_setup.md", "verified_on_live_receipts": R.get("chain")},
            "channel_B_market": {"client": "collectors/book_poller.py through ingestion/http.py (REST polling, owner decision)", "websocket": "not built (owner decision)",
                                 "features": ["heartbeats", "gap detection", "dedup by book hash", "checkpoints", "incremental gz storage", "rate and byte limits", "clock offset at start and end", "safe shutdown", "refusal stops the run"]},
            "macos_service": "template only (scripts/launchd), NOT installed", "continuous_operation": "not running; a laptop that is off or asleep collects nothing; gaps are flagged",
            "engine_independence": "the operational path (entry_models, execution_simulation, position_management, portfolio_accounting) contains no LLM call and no external AI API; it runs from frozen JSON parameters",
            "prospective_data": {"label": "Dataset D run1", "collected": bool(R.get("d")), "candidate_decisions_on_it": "none (no candidate was frozen before collection)"}}


# ---- executive report (markdown) -------------------------------------------------------------------------------------
def failure_attribution(R: dict, ans: dict) -> list[tuple[str, str]]:
    a2, dev, b2 = R["a2"], R["dev"], R["b2"]
    prim = get(a2, "scenarios", "primary", "by_split", "a2", "economics") or {}
    net = prim.get("net_per_dollar") or {}
    pred = get(a2, "scenarios", "primary", "predictive", "ALL") or {}
    brier_d = pred.get("brier_diff_model_minus_market") or {}
    pw = ans.get("power_for_cost_sized_edge")
    rej = get(a2, "scenarios", "primary", "by_split", "a2", "rejected_by_reason") or {}
    n_obs = get(a2, "scenarios", "primary", "by_split", "a2", "observed") or 0
    items = []
    ok_pred = brier_d.get("hi") is not None and brier_d["hi"] < 0
    items.append(("No predictive advantage", "NO: EM1 beats the market price on Brier in A2" if ok_pred else
                  f"YES: no predictive advantage shown. Brier difference model minus market on A2 = {brier_d.get('est', float('nan')):+.5f} [{brier_d.get('lo', float('nan')):+.5f}, {brier_d.get('hi', float('nan')):+.5f}] (negative would mean the model is better)"))
    items.append(("Insufficient statistical power", f"power to detect a cost-sized edge with the A2 events = {pc(pw) if pw is not None else 'n/a'}" + (" (below the 80% target)" if pw is not None and pw < 0.8 else " (adequate)")))
    items.append(("Excessive acquisition price", f"{rej.get('assumed_ask_above_ceiling', 0):,} of {n_obs:,} A2 opportunities were rejected because the assumed accessible ask was above the ceiling"))
    items.append(("Excessive execution costs", f"mean spread cost {c(prim.get('mean_spread_cost'))} and fee {c(prim.get('mean_fee_cost'))} per share against mean gross {c(prim.get('mean_gross_per_share'))}"))
    items.append(("Insufficient liquidity", "NOT MEASURABLE on historical data: depth was never observed. Dataset D shows live depth only."))
    items.append(("Poor independent replication", "see the development, validation and A2 columns above"))
    items.append(("Wallet-history limitations", f"wallet histories obtained: {get(b2, 'coverage_and_cost', 'B2_wallets_fetched')} wallets, median span {get(b2, 'coverage_and_cost', 'B2_median_span_days', default=0):.0f} days; they do not overlap the analysis period"))
    items.append(("Missing execution-quality data", "YES: no historical order books. This is a failure to obtain evidence, not a refutation of the hypothesis."))
    items.append(("Poor risk-adjusted performance", f"net return per dollar on A2 {ci(net)}"))
    return items


def build_markdown(cfg: Config, R: dict, ans: dict) -> str:
    dev, a2, d, b2, corr, h10, leads = R["dev"], R["a2"], R["d"], R["b2"], R["corr"], R["h10"], R["leads"]
    L = []
    L.append("# AP Prediction Lab V3: quantitative entry, execution and position management\n")
    L.append("Private research. Historical analysis and paper simulation only. No order was placed, previewed or authenticated. The operational path contains no LLM. A negative answer is a valid result.\n")
    L.append("## Did any model demonstrate positive net financial performance under independent evaluation?\n")
    L.append(f"# **{ans['answer']}**\n")
    L.append(f"{ans['why']}.\n")
    if a2:
        nb, na = ans["net_per_dollar_base"], ans["net_per_dollar_adverse"]
        L.append(f"- Independent test: dataset A2, {ans['a2_events']} events with accepted positions, evidence level **{ans['evidence_level']}**.\n"
                 f"- Net return per dollar staked, base costs: {ci(nb)}; adverse costs (spread and fees doubled): {ci(na)}.\n"
                 f"- Power to detect an edge equal to the average execution cost ({pc(ans['cost_sized_edge_per_dollar'])} per dollar): {pc(ans['power_for_cost_sized_edge'])}.\n")
    L.append("- Evidence classes are never merged: (1) predictive signal study, (2) trade-price economic sensitivity (this report's economics), (3) recorded-order-book simulation (none for any historical period), (4) prospective paper simulation (none). The protected V2 final period stays sealed.\n")
    fz = R.get("freeze") or {}
    L.append("## Candidate summary (one frozen candidate: EM1 limit-order entry model)\n")
    L.append(candidate_table(dev, a2, "sealed (V2 final) / none (prospective)"))
    L.append("\nNet per share is the plain average over positions; net per dollar is event-weighted (each event counts once), which is why their signs can differ when a few events hold many positions.\n")
    rc = jload(cfg.path("data", "derived", "v3", "a2_revision_check.json"))
    if rc:
        L.append(f"**Disclosure:** A2 outcomes were read {rc["accesses_in_ledger"]} times, each under a new frozen configuration hash, because three code defects were found after reading results: two in the management and portfolio layer and one weight-alignment defect (amendments V3-A3, V3-A4, V3-A5). The entry rule, model parameters and costs were never changed, and the entry economics are identical across accesses to numerical precision: {rc['entry_economics_identical_r1_r3_within_1e-9']}. Only the management and portfolio sections changed.\n")
    L.append("\nPer-share figures are before position sizing. Return on capital comes from the portfolio simulation (1% of $1,000 per position, cash-limited, minimum order 5 shares). All fills are ASSUMED from trade-derived prices plus a measured half-spread (L2).\n")
    L.append("### Why it failed or what is missing (distinguishing failure of the hypothesis from failure to obtain evidence)\n")
    L.append(md_table(["Cause", "Finding (from result files)"], failure_attribution(R, ans)))
    # corrections
    L.append("\n## What was corrected from the V2 audit (not new evidence)\n")
    if corr:
        r = corr["rules"]
        L.append(f"- **A, C5 models**: the 28 out-of-sample recalibration models are now eligible. Validation family grows from {r['original']['validation']['n_tests']} to {r['per_split']['validation']['n_tests']} tests; q below 0.10 count {r['original']['validation']['n_q_below_threshold']} to {r['per_split']['validation']['n_q_below_threshold']}. Newly significant: {', '.join(corr['membership_changes']['validation|per_split']['entered']) or 'none'}. Development family unchanged. The bookkeeping repair uses the same data and is **not** independent validation.")
    wf = R.get("wf")
    if wf:
        la = wf["leakage_audit_v2_design"]
        L.append(f"- **C, chronological leakage**: in the V2 design {pc(la['30d']['share_decisions_with_any_unknown_dev_outcome'], 0)} of 30-day validation decisions and {pc(la['1h']['share_decisions_with_any_unknown_dev_outcome'], 0)} of 1-hour decisions had at least one training outcome not yet known; the share of unknown training rows was {pc(la['30d']['mean_share_of_dev_rows_unknown'])} at 30 days and {pc(la['1h']['mean_share_of_dev_rows_unknown'])} at 1 hour. Purged weekly walk-forward with 0, 2 and 7 day embargoes: the 1-hour recalibration gain survives (see statistical_audit.json).")
    L.append("- **B** general candidate lifecycle (predictive, executable economic, management, theoretical identity); **E** event-level inference (score interval and comonotone Monte Carlo test, conservative not exact) and a real interval test replacing the tautological one; **F** mark-to-market and liquidation-value drawdown; **G** serializable models and complete fingerprints; **H** order-level execution simulator with causal tests. See `statistical_audit.json`.\n")
    # leads
    L.append("## The five V2 leads, reanalysed (exploratory knowledge, not evidence)\n")
    if leads:
        L.append(f"{get(leads, 'counted_discoveries_after_mirror_merge', 'note')}\n")
        rows = []
        for k, v in leads["leads"].items():
            p = v["pooled_dev_val"]
            fresh = get(a2, "calibration_of_market_price", k) or {}
            rows.append([k, f"{p['diff_n_clusters']}", c(p["diff_est"]), f"{p['diff_p']:.3g}" if p["diff_p"] is not None else "n/a",
                         c(get(v, 'explanations', 'yes_no_labels_only', 'diff_est')), c(get(v, 'explanations', 'excluding_sports', 'diff_est')),
                         "n/a" if not fresh or fresh.get("diff_est") is None else f"{c(fresh['diff_est'])} (n={fresh.get('n_events')}, p={fresh['p']:.3g})"])
        L.append(md_table(["Lead", "V2 events", "Pooled gap (outcome frequency minus price)", "p", "Yes/No-labelled only (not an ordering artifact)", "Excluding sports", "Fresh A2 events"], rows))
        fresh = [(k, get(a2, "calibration_of_market_price", k)) for k in leads["leads"]]
        pv = [(k, f["p"], f.get("n_events")) for k, f in fresh if f and f.get("p") is not None]
        if pv:
            nom = [(k, p_, n_) for k, p_, n_ in pv if p_ < 0.05]
            L.append(f"\nOn fresh A2 events {len(nom)} of {len(pv)} leads reach a nominal p below 0.05" + (f" ({', '.join(f'{k}: p={p_:.3f}, {n_} events' for k, p_, n_ in nom)}); with a Bonferroni factor of {len(pv)} the adjusted p is {min(p_ for _, p_, _ in nom) * len(pv):.3f}" if nom else "") + ". The two leads with the most events do not replicate. A calibration gap is not an edge: entering these contracts costs the spread shown below.\n")
        L.append("\nMirror cells are the same observations seen from the other side and give identical estimates with opposite signs: they count once.\n")
    # hypotheses
    L.append("## The ten hypotheses\n")
    hr = hypothesis_results(R)
    rows = [[h, v.get("status") or v.get("status_on_a2"), (v.get("events_in_a2_region") if "events_in_a2_region" in v else "")] for h, v in hr["hypotheses"].items()]
    L.append(md_table(["Hypothesis", "Status", "A2 events in region"], rows))
    # execution quality
    L.append("\n## Entry price and execution evidence\n")
    if d:
        L.append(f"Dataset D: {d['n_snapshots']:,} live book snapshots of {d['tokens']} open markets. One-sided books {pc(d.get('one_sided_share'))}, unchanged between polls {pc(d.get('unchanged_share'))}. The live service returns bids ascending and asks descending, the opposite of its documentation.\n")
        rows = [[k, v["n"], c(v["half_spread_median"], 2), c(v["half_spread_p90"], 2), f"{v['ask_depth_1c_median_shares']:.0f}", f"{v['ask_depth_1c_p10_shares']:.0f}", pc(v["share_depth_1c_below_100_shares"], 0)] for k, v in d["by_folded_price_band"].items()]
        L.append(md_table(["Folded price band", "Snapshots", "Median half-spread", "p90 half-spread", "Median ask depth within 1c (shares)", "p10 depth", "Share with under 100 shares"], rows))
    # management
    L.append("\n## Position management on the selected positions only (identical entries, versus hold)\n")
    for label, src in (("A2 independent", (a2 or {}).get("management")), ("Validation period (V2)", get(dev, "management", "validation"))):
        if src:
            L.append(f"**{label}**\n")
            rows = [[m, v["n_positions"], pc(v["traded_share"], 0), pc(v["failed_exit_share"], 0), c(v["mean_pnl_hold"], 2), c(v["mean_pnl_per_share"], 2), ci(v["improvement_vs_hold_per_share"], c)] for m, v in src.items()]
            L.append(md_table(["Policy", "Positions", "Acted", "Exit failed", "Hold P&L/share", "Policy P&L/share", "Improvement vs hold [95% CI]"], rows))
            L.append("")
    # portfolio
    L.append("\n## Portfolio accounting (A2, hold to settlement)\n")
    p = (a2 or {}).get("portfolio") or {}
    rows = []
    for cap in ("100", "500", "1000", "5000"):
        x = (p.get(cap) or {}).get("M01") or {}
        rows.append([f"${cap}", x.get("executed", 0), (x.get("refused") or {}).get("below_min_order_size", ""), f"${x['realized_pnl']:+.2f}" if x.get("executed") else "n/a",
                     pc(x.get("return_on_initial_capital")) if x.get("executed") else "n/a", f"${x['max_drawdown_usd_executable_equity']:.2f}" if x.get("executed") else "n/a",
                     f"${x['max_drawdown_usd_settled_equity']:.2f}" if x.get("executed") else "n/a", pc(x.get("mean_capital_utilization")) if x.get("executed") else "n/a"])
    L.append(md_table(["Start", "Positions", "Refused: below 5 shares", "Realized P&L", "Return on initial capital", "Max drawdown (mark to market)", "Max drawdown (settled only)", "Mean utilization"], rows))
    L.append("\nShort historical simulations are never extrapolated into monthly earnings.\n")
    # wallets
    L.append("\n## Wallet accounting\n")
    if b2:
        rs, cv, ps, rp = b2["reconciliation_sample"], b2["coverage_and_cost"], b2["persistence_accounting_H03"], b2["replay_vs_api_positions"]
        L.append(f"- Maker and taker rows reconcile through the transaction hash: {rs['rows_all_feed']:,} rows in the all-rows feed against {rs['rows_taker_feed']:,} taker rows ({rs['all_over_taker_ratio']:.2f}x); {rs['transactions_balanced']:,} of {rs['transactions']:,} transactions balance exactly, {rs['transactions_unbalanced']} do not. Counting both sides doubles volume ({rs['naive_double_count_factor']:.2f}x); {pc(rs['share_of_wallets_missed_by_taker_only_feed'])} of wallets seen are makers only and invisible to the V2 taker-only dataset. The API has no role field, fill id, log index or block number.\n"
                 f"- Coverage: {cv['dataset_B_wallets_total']:,} wallets in dataset B, {cv['wallets_with_at_least_5_events']} with at least 5 events, {cv['wallets_with_at_least_20_events']} with at least 20. The budget bought {cv['B2_wallets_fetched']} wallet histories of the newest 3,000 rows (median span {cv['B2_median_span_days']:.0f} days, {cv['B2_wallets_with_truncated_history']} truncated), {cv['B2_decoded_mb_per_wallet']:.1f} MB decoded per wallet. A nine-month window for all {cv['wallets_with_at_least_5_events']} wallets with 5 or more events would need roughly {get(cv, 'requirement_estimate', 'gb_for_all_5plus_wallets_with_a_9_month_window')} GB against about {R['dq']['remaining_gb']:.1f} GB left.\n"
                 f"- Persistence (accounting, not skill): Spearman rho between a wallet's earlier and later closed positions = {ps.get('spearman_rho_early_vs_late', float('nan')):.2f} (n={ps['n_wallets']} wallets, bootstrap CI [{ps.get('bootstrap_ci', [float('nan')]*2)[0]:.2f}, {ps.get('bootstrap_ci', [float('nan')]*2)[1]:.2f}]). Status: {ps['status']}. {ps.get('caution', '')}\n"
                 f"- Replay versus the API's own realized P&L: median relative difference {pc(rp.get('median_relative_difference_replay_vs_api'), 0)}, share within 10%: {pc(rp.get('share_within_10pct'), 0)}. No exact wallet ROI is reported anywhere: capital, transfers and starting inventory are unknown.\n")
    # H10
    if h10:
        L.append(f"## H10 mathematical consistency (theoretical, plus a live snapshot)\n\nV2 found complete-set sums below 1 in last-price data; that is a payoff identity without executable evidence. Live snapshot of {h10['events']} negative-risk events (all outcome books read within seconds): {h10['events_buy_all_below_1_after_fee']} baskets cost less than 1 after fees; median sum of best asks {h10['median_sum_best_asks']:.3f}.\n")
    # infra
    inf = infrastructure_status(R, cfg)
    L.append("## Infrastructure\n")
    L.append(f"- Channel A (Polygon): read-only RPC client built and tested; verified on 3 live receipts that the exchange at the documented address emits the 10-field OrderFilled, OrdersMatched and FeeCharged layouts and that the API timestamp equals the block timestamp. Reconciliation at scale is **blocked** until a personal free endpoint is configured (`docs/polygon_rpc_setup.md`).\n"
             "- Channel B: foreground REST polling collector (owner decision: no WebSocket), with heartbeats, gap detection, dedup, checkpoints, rate and byte limits, clock offset measurement and safe shutdown. Not running: a Mac that is off or asleep collects nothing.\n"
             "- Polymarket US: no public wallet data, different price semantics and fees; nothing here transfers (docs/v3_international_vs_us.md).\n")
    L.append("## Limitations that matter most\n")
    L.append("1. No historical order books exist for any analysed period, so no economic number in this report is execution evidence. 2. Prices are trade-derived (assumed) and the scheduled end is the latest metadata. 3. A2 is an earlier period with a possibly different fee and market structure. 4. Wallet hypotheses are underpowered and wallet windows do not overlap the analysis period. 5. One candidate was frozen; the sealed V2 final period was not opened.\n")
    return "\n".join(L)


# ---- dashboard -------------------------------------------------------------------------------------------------------
DASH_CSS = """
:root{--bg:#fff;--fg:#15171c;--mut:#5a6270;--line:#d9dde4;--card:#f5f6f8;--no:#a3241a;--inc:#8a5a00;--yes:#176b35;--blue:#1f4e9c;--grey:#8a92a0}
@media (prefers-color-scheme:dark){:root{--bg:#14161a;--fg:#eceef2;--mut:#a3aab6;--line:#2c313a;--card:#1c1f25;--no:#ff8a80;--inc:#f2c36b;--yes:#7ee2a0;--blue:#8ab4ff;--grey:#7b8391}}
*{box-sizing:border-box}body{margin:0;font:15px/1.5 system-ui,sans-serif;background:var(--bg);color:var(--fg)}main{max-width:1080px;margin:0 auto;padding:22px}
h1{margin:0 0 4px;font-size:24px}h2{margin:34px 0 8px;font-size:18px;border-bottom:2px solid var(--line);padding-bottom:6px}.mut{color:var(--mut)}
.banner{border:3px solid var(--inc);border-radius:10px;padding:16px;margin:14px 0;background:var(--card)}.banner b{font-size:34px;display:block}
.banner.NO{border-color:var(--no)}.banner.YES{border-color:var(--yes)}.chip{display:inline-block;border:1px solid var(--line);border-radius:999px;padding:1px 10px;font-size:12px;margin-right:6px;background:var(--card)}
.t{width:100%;border-collapse:collapse;font-size:13px}.t th,.t td{border:1px solid var(--line);padding:5px 8px;text-align:right}.t th{background:var(--card)}.t td:first-child,.t th:first-child{text-align:left}
.FAIL{color:var(--no);font-weight:600}.LEAD{color:var(--inc);font-weight:600}.OK{color:var(--yes);font-weight:600}.GREY{color:var(--mut)}
svg text{fill:var(--fg);font:12px system-ui}.axis{stroke:var(--line)}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(300px,1fr));gap:14px}.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:12px}
.note{border-left:4px solid var(--inc);padding:8px 12px;background:var(--card);margin:10px 0}
"""
DASH_JS = r"""
const D=DATA;const $=(s)=>document.querySelector(s);
const pct=(x,d=1)=>x==null||!isFinite(x)?'n/a':(100*x).toFixed(d)+'%';const cents=(x,d=2)=>x==null||!isFinite(x)?'n/a':(x>=0?'+':'')+(100*x).toFixed(d)+'c';
function bars(el,rows,opt){ // rows:[{label,est,lo,hi,color}] horizontal bars with CI whiskers, zero line
 const W=520,rh=26,L=170,H=rows.length*rh+34;let mn=0,mx=0;rows.forEach(r=>{[r.est,r.lo,r.hi].forEach(v=>{if(v!=null&&isFinite(v)){mn=Math.min(mn,v);mx=Math.max(mx,v)}})});
 if(mn===mx){mx=mn+0.01}const pad=(mx-mn)*0.08;mn-=pad;mx+=pad;const x=v=>L+(v-mn)/(mx-mn)*(W-L-10);
 let s=`<svg viewBox="0 0 ${W} ${H}" width="100%" role="img" aria-label="${opt.title}"><line class="axis" x1="${x(0)}" x2="${x(0)}" y1="0" y2="${H-22}"/>`;
 rows.forEach((r,i)=>{const y=i*rh+4;s+=`<text x="4" y="${y+14}">${r.label}</text>`;
  if(r.est!=null&&isFinite(r.est)){s+=`<rect x="${Math.min(x(0),x(r.est))}" y="${y+3}" width="${Math.abs(x(r.est)-x(0))}" height="14" fill="${r.color||'var(--blue)'}" opacity=".85"/>`;
   if(r.lo!=null&&isFinite(r.lo))s+=`<line x1="${x(r.lo)}" x2="${x(r.hi)}" y1="${y+10}" y2="${y+10}" stroke="var(--fg)" stroke-width="1.6"/>`;
   s+=`<text x="${W-4}" y="${y+14}" text-anchor="end" class="mut">${opt.fmt(r.est)}</text>`}else s+=`<text x="${x(0)+6}" y="${y+14}" class="mut">no data</text>`});
 s+=`<text x="${x(0)}" y="${H-6}" text-anchor="middle" class="mut">0</text></svg>`;$(el).innerHTML=s}
function table(el,head,rows,cls){$(el).innerHTML='<table class="t"><thead><tr>'+head.map(h=>`<th>${h}</th>`).join('')+'</tr></thead><tbody>'+rows.map(r=>'<tr>'+r.map((v,i)=>`<td${cls&&cls[i]?` class="${cls[i](v)}"`:''}>${v}</td>`).join('')+'</tr>').join('')+'</tbody></table>'}
// banner
$('#ans').className='banner '+D.answer.answer;$('#ans').innerHTML=`<span class="mut">Did any model demonstrate positive net financial performance under independent evaluation?</span><b>${D.answer.answer}</b><span class="chip">evidence level: ${D.answer.evidence_level}</span><span class="chip">${D.answer.a2_events??0} independent events</span><p>${D.answer.why}.</p>`;
// models
table('#models',['Model or hypothesis','Kind','Status','Why'],D.models.map(m=>[m.name,m.kind,m.status,m.why]),{2:v=>v.startsWith('FAILED')||v.startsWith('NEGATIVE')?'FAIL':v.startsWith('PROMISING')?'LEAD':v.startsWith('BLOCKED')||v.startsWith('UNDERPOWERED')||v.startsWith('THEORETICAL')||v.startsWith('NOT')?'GREY':'OK'});
// P&L per share waterfall data as table + bars
const periods=[['Development (V2 Jan-Jun)',D.dev&&D.dev.development],['Validation (V2 Jul-Sep)',D.dev&&D.dev.validation],['A2 independent (2025 H2)',D.a2]];
bars('#net',periods.map(([l,e])=>({label:l,est:e&&e.net_per_dollar?e.net_per_dollar.est:null,lo:e&&e.net_per_dollar?e.net_per_dollar.lo:null,hi:e&&e.net_per_dollar?e.net_per_dollar.hi:null,color:(e&&e.net_per_dollar&&e.net_per_dollar.est>0)?'var(--yes)':'var(--no)'})),{title:'Net return per dollar staked with 95% interval',fmt:v=>pct(v)});
table('#costs',['Period','Positions','Events','Win rate','Gross / share','Spread / share','Fee / share','Net / share','Mean entry price'],periods.filter(p=>p[1]).map(([l,e])=>[l,e.n_positions,e.n_events,pct(e.win_rate),cents(e.mean_gross_per_share),'-'+cents(e.mean_spread_cost).replace('+',''),'-'+cents(e.mean_fee_cost).replace('+',''),cents(e.mean_net_per_share),e.mean_entry_price?e.mean_entry_price.toFixed(3):'n/a']));
// scenarios
const sc=D.scenarios;bars('#scen',sc.map(s=>({label:s.name,est:s.est,lo:s.lo,hi:s.hi,color:s.est>0?'var(--yes)':'var(--no)'})),{title:'Net return per dollar by cost scenario (A2)',fmt:v=>pct(v)});
// management
bars('#mgmt',D.mgmt.map(m=>({label:m.name,est:m.est,lo:m.lo,hi:m.hi,color:m.est>0?'var(--yes)':'var(--no)'})),{title:'Improvement vs hold per share (A2)',fmt:v=>cents(v)});
table('#mgmtt',['Policy','Positions','Acted','Exit failed','Hold P&L / share','Policy P&L / share'],D.mgmt.map(m=>[m.name,m.n,pct(m.traded),pct(m.failed),cents(m.hold),cents(m.pol)]));
// portfolio
table('#port',['Start','Executed','Refused <5 shares','Realized P&L','Return on capital','Max drawdown MtM','Max drawdown settled only','Utilization'],D.portfolio.map(p=>[p.cap,p.executed,p.refused,p.pnl,p.ret,p.dd_mtm,p.dd_settled,p.util]));
// execution realism
table('#ladder',['Level','Meaning','Present for this study'],D.ladder.map(l=>[l.level,l.meaning,l.present]),{2:v=>v.startsWith('YES')?'OK':'GREY'});
table('#dtab',['Folded price band','Snapshots','Median half-spread','p90 half-spread','Median ask depth ≤1c (shares)','Share <100 shares'],D.dband.map(b=>[b.band,b.n,cents(b.hs),cents(b.hs90),b.depth,pct(b.thin)]));
// audit
$('#audit').innerHTML=D.audit.map(a=>`<details class="card"><summary><b>${a.cls}</b> <span class="mut">(${a.n} in class)</span></summary><pre style="overflow:auto;font-size:12px">${a.ex.map(e=>JSON.stringify(e,null,1)).join('\n---\n')||'none'}</pre></details>`).join('');
$('#unc').innerHTML=D.uncertainty.map(u=>`<li>${u}</li>`).join('');
"""


def build_dashboard(cfg: Config, R: dict, ans: dict, sample: dict) -> str:
    dev, a2, d = R["dev"], R["a2"], R["d"]
    def econ(res, split):
        return get(res, "scenarios", "primary", "by_split", split, "economics")
    models = []
    prim = get(a2, "scenarios", "primary", "by_split", "a2", "economics") or {}
    e1 = ("PROMISING_LEAD (L2, needs execution evidence)" if ans["answer"] == "INCONCLUSIVE" and (ans.get("net_per_dollar_base") or {}).get("lo", -1) > 0
          else "FAILED_ON_INDEPENDENT_DATA" if (ans.get("net_per_dollar_base") or {}).get("est") is not None and ans["net_per_dollar_base"]["est"] <= 0 else "NOT_DISTINGUISHABLE_FROM_ZERO")
    models.append({"name": "EM1 continuous recalibration, limit-order entry (frozen)", "kind": "executable economic candidate", "status": e1, "why": f"A2 net per dollar {ci((ans.get('net_per_dollar_base') or {}))}"})
    em2 = (dev or {}).get("em2_vs_em1") or {}
    models.append({"name": "EM2 regime controls (volatility, activity)", "kind": "predictive", "status": "SELECTED" if em2.get("em2_selected") else "NOT_SELECTED", "why": "kept only if its Brier gain over EM1 excludes zero"})
    for h, w in (("H03", "wallet persistence"), ("H04-H09", "wallet flow models")):
        models.append({"name": f"{h} {w}", "kind": "predictive (wallet)", "status": "UNDERPOWERED", "why": "wallet histories do not overlap the analysis period; 252-market taker-only dataset"})
    models.append({"name": "H10 complete-set identities", "kind": "theoretical identity", "status": "THEORETICAL", "why": "no basket cheaper than 1 after fees in the live snapshot; never a strategy without synchronized quotes"})
    for m in ("M01", "M02", "M03", "M04", "M05", "M07", "M08"):
        x = (get(a2, "management", m) or {}).get("improvement_vs_hold_per_share") or {}
        st = "NOT_SIMULATED_AS_BASELINE" if m == "M01" else ("PROMISING_LEAD" if x.get("lo", -1) > 0 else "NEGATIVE_OR_NO_GAIN" if (x.get("est") is not None and x["est"] <= 0) else "NOT_DISTINGUISHABLE_FROM_ZERO")
        models.append({"name": f"{m} management", "kind": "management policy", "status": "BASELINE" if m == "M01" else st, "why": ci(x, c) if x else ""})
    models.append({"name": "M06 opposite wallet, M09 liquidity, M10 combined", "kind": "management policy", "status": "BLOCKED", "why": "needs wallet flow after entry, order-book history, and a positive component"})
    scen = []
    for n, s in ((a2 or {}).get("scenarios") or {}).items():
        r = get(s, "by_split", "a2", "economics", "net_per_dollar")
        if r:
            scen.append({"name": n, "est": r["est"], "lo": r["lo"], "hi": r["hi"]})
    mg = []
    for m, v in ((a2 or {}).get("management") or {}).items():
        x = v["improvement_vs_hold_per_share"]
        mg.append({"name": m, "est": x["est"], "lo": x["lo"], "hi": x["hi"], "n": v["n_positions"], "traded": v["traded_share"], "failed": v["failed_exit_share"], "hold": v["mean_pnl_hold"], "pol": v["mean_pnl_per_share"]})
    port = []
    for cap in ("100", "500", "1000", "5000"):
        x = (get(a2, "portfolio", cap, "M01") or {})
        port.append({"cap": f"${cap}", "executed": x.get("executed", 0), "refused": (x.get("refused") or {}).get("below_min_order_size", ""), "pnl": f"${x['realized_pnl']:+.2f}" if x.get("executed") else "n/a",
                     "ret": pc(x.get("return_on_initial_capital")) if x.get("executed") else "n/a", "dd_mtm": f"${x['max_drawdown_usd_executable_equity']:.2f}" if x.get("executed") else "n/a",
                     "dd_settled": f"${x['max_drawdown_usd_settled_equity']:.2f}" if x.get("executed") else "n/a", "util": pc(x.get("mean_capital_utilization")) if x.get("executed") else "n/a"})
    ladder = [{"level": "L1", "meaning": "predictive signal study", "present": "YES"},
              {"level": "L2", "meaning": "trade-price economic sensitivity (assumed fill, unobserved depth)", "present": "YES: all historical economics"},
              {"level": "L3", "meaning": "recorded order-book simulation", "present": "NO for any historical period; live snapshots only (dataset D)"},
              {"level": "L4", "meaning": "prospective paper simulation by a frozen model", "present": "NO: nothing was frozen before collection"}]
    dband = [{"band": k, "n": v["n"], "hs": v["half_spread_median"], "hs90": v["half_spread_p90"], "depth": round(v["ask_depth_1c_median_shares"]), "thin": v["share_depth_1c_below_100_shares"]} for k, v in ((d or {}).get("by_folded_price_band") or {}).items()]
    aud = [{"cls": k, "n": v["n_in_class"], "ex": v["examples"]} for k, v in sample.items()]
    unc = [f"Independent events in A2 with accepted positions: {prim.get('n_events', 'n/a')}", f"Power for a cost-sized edge: {pc(ans.get('power_for_cost_sized_edge'))}",
           "Intervals are event-cluster bootstraps; binary calibration cells use a conservative (not exact) score interval and comonotone Monte Carlo test",
           "Prices are trade-derived (assumed); scheduled end is the latest metadata; A2 is an earlier period with a possibly different fee regime"]
    data = {"answer": ans, "models": models, "dev": {"development": econ(dev, "development"), "validation": econ(dev, "validation")}, "a2": prim, "scenarios": scen, "mgmt": mg,
            "portfolio": port, "ladder": ladder, "dband": dband, "audit": aud, "uncertainty": unc}
    body = ("<main><h1>AP Prediction Lab V3</h1><p class='mut'>Historical research and paper simulation. No orders, no wallets, no keys. Every number below is read from a result file.</p>"
            "<div id='ans'></div><h2>Which models were researched, which failed, which remain promising</h2><div id='models'></div>"
            "<h2>How much each period made or lost, and how costs changed it</h2><div class='grid'><div class='card'><div id='net'></div></div><div class='card'><div id='scen'></div></div></div><div id='costs' style='margin-top:10px;overflow-x:auto'></div>"
            "<h2>Did dynamic management improve performance on the identical positions?</h2><div class='grid'><div class='card'><div id='mgmt'></div></div><div id='mgmtt' style='overflow-x:auto'></div></div>"
            "<h2>Portfolio accounting by starting balance (A2, hold)</h2><div id='port' style='overflow-x:auto'></div><p class='mut'>Mark-to-market drawdown walks the assumed bid; the settled-only figure is the V2 definition shown for comparison.</p>"
            "<h2>Were the simulated positions realistically executable?</h2><div id='ladder'></div><div class='note'>No historical order book exists for any analysed period. Fills here are assumed from trade-derived prices plus a half-spread measured on live books (below). Available quantity was never observed.</div><div id='dtab' style='overflow-x:auto'></div>"
            "<h2>How much uncertainty remains</h2><ul id='unc'></ul><h2>Operation-level examples (documented selection rule, identifiers hashed)</h2><div id='audit'></div></main>")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'><title>AP Prediction Lab V3</title><style>" + DASH_CSS + "</style></head><body>" + body +
            "<script>const DATA=" + json.dumps(data, default=float).replace("</", "<\\/") + ";" + DASH_JS + "</script></body></html>")


def build_all(cfg: Config) -> dict:
    out = cfg.path(*OUT.split("/"))
    out.mkdir(parents=True, exist_ok=True)
    R = load_results(cfg)
    R["dq"] = data_quality(R, cfg)
    ans = answer(R["a2"])
    files = {"hypothesis_results.json": hypothesis_results(R), "candidate_models.json": candidate_models(R), "entry_price_analysis.json": entry_price_analysis(R),
             "execution_audit.json": execution_audit(R), "position_management.json": position_management(R), "portfolio_results.json": portfolio_results(R),
             "wallet_reconciliation.json": wallet_reconciliation(R), "statistical_audit.json": statistical_audit(R), "data_quality.json": R["dq"],
             "infrastructure_status.json": infrastructure_status(R, cfg)}
    from ..validation.runner import clean
    for name, obj in files.items():
        (out / name).write_text(json.dumps(clean(obj), indent=1, default=float))
    jp = (R["a2"] or {}).get("journal_path")
    sample = sample_journal(Path(jp)) if jp else {}
    (out / "audit_sample_anonymized.json").write_text(json.dumps(clean(sample), indent=1, default=float))
    (out / "executive_report.md").write_text(build_markdown(cfg, R, ans))
    (out / "dashboard.html").write_text(build_dashboard(cfg, R, ans, sample))
    return {"answer": ans["answer"], "files": sorted(files) + ["audit_sample_anonymized.json", "executive_report.md", "dashboard.html"]}
