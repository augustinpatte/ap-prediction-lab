"""Orchestration of the V3 evidence chain. Steps are separate functions so that each writes its own result file and the
order (amendment, development, freeze, A2, reports) can be audited. Everything is L2 (no historical order book)."""
from __future__ import annotations

import glob
import json
import time
from pathlib import Path

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..calibration.stats import ratio_summary
from ..config import Config
from ..entry_models import decide as D
from ..entry_models.em1 import Bundle
from ..portfolio_accounting import sim as PS
from ..statistics.core import brier, log_loss_terms
from ..validation.runner import clean
from . import a2_gate, execution_quality as EQ, fingerprint, pipeline as P, power

PRIMARY = {"latency_s": 600.0, "k": 1.0, "fee_mult": 1.0, "spread_mult": 1.0}
SENSITIVITY = {"latency_5s": {"latency_s": 5.0}, "latency_60s": {"latency_s": 60.0}, "no_fees": {"fee_mult": 0.0},
               "fees_x2": {"fee_mult": 2.0}, "no_spread": {"spread_mult": 0.0}, "spread_x2": {"spread_mult": 2.0},
               "adverse(spread_x2,fees_x2)": {"spread_mult": 2.0, "fee_mult": 2.0}, "k=0": {"k": 0.0}, "k=2": {"k": 2.0},
               "optimistic_flat_half_spread_1c": {"flat_half_spread": 0.01}}
DERIVED = "data/derived/v3"


class ConfigDrift(RuntimeError):
    pass


def frozen_params(body: dict) -> dict:
    """The primary parameters AS FROZEN. V3 froze k, latency, fee and spread multipliers in the manifest but the evaluator read the
    module constants PRIMARY (audit finding 14: duplicated mutable configuration). The evaluator now takes the manifest values and
    refuses to run if the module constants have drifted away from them."""
    got = {k: body[k] for k in ("latency_s", "k", "fee_mult", "spread_mult")}
    drift = {k: (got[k], PRIMARY[k]) for k in got if abs(float(got[k]) - float(PRIMARY[k])) > 1e-12}
    if drift:
        raise ConfigDrift(f"module constants differ from the frozen manifest: {drift}")
    return got


def derived(cfg: Config) -> Path:
    p = cfg.path(*DERIVED.split("/"))
    p.mkdir(parents=True, exist_ok=True)
    return p


# ---- step 1: measured costs from dataset D, then the amendment ------------------------------------------------
def d_summary(cfg: Config) -> dict:
    rows, meta = [], {}
    for seg in sorted(glob.glob(str(cfg.path("data", "prospective", "books_*.jsonl.gz")))):
        r, m = EQ.load(Path(seg))
        rows += r
        meta.update(m)
    return EQ.summarize(rows, meta)


def amend_half_spread(cfg: Config, summary: dict) -> list:
    """Append amendment V3-A2 to the preregistration with the MEASURED half-spreads. Written before any A2 outcome is
    read (and before the development/validation economics are produced)."""
    bands = EQ.bands_from_summary(summary)
    path = cfg.path("config", "preregistration_v3.yaml")
    text = path.read_text()
    if "id: V3-A2" in text:
        return bands
    lines = [f"  - id: V3-A2", f'    date: "{time.strftime("%Y-%m-%d", time.gmtime())}"', "    results_seen: false      # no V3 economic result existed",
             "    change: >",
             "      Half-spread assumption fixed from the median half-spread of Dataset D live order-book snapshots, by folded",
             "      price band (distance of the contract price from 0 or 1). Measured medians are applied to BOTH sides of a",
             "      market through the fold. Adverse scenario = 2x. The measurement is of live books in late November 2026",
             "      and is an ASSUMPTION for earlier periods.",
             "    measured_half_spread_bands: " + json.dumps([[round(a, 3), round(b, 3), round(h, 5)] for a, b, h in bands]),
             f"    n_snapshots: {summary['n_snapshots']}", f"    tokens: {summary['tokens']}"]
    path.write_text(text.rstrip("\n") + "\n" + "\n".join(lines) + "\n")
    return bands


def load_bands(cfg: Config) -> list:
    import yaml
    am = [a for a in yaml.safe_load(cfg.path("config", "preregistration_v3.yaml").read_text())["amendments"] if a["id"] == "V3-A2"]
    if not am:
        raise RuntimeError("amendment V3-A2 (measured half-spreads) is missing: run the cost step first")
    return [tuple(b) for b in am[0]["measured_half_spread_bands"]]


# ---- shared evaluation helpers ----------------------------------------------------------------------------------
def predictive(J: pl.DataFrame, B: int = 2000) -> dict:
    """EM1 versus the market price, Brier and log loss, event-cluster CI, per horizon and pooled. Needs y."""
    d = J.filter(pl.col("p_hat").is_not_null() & pl.col("y").is_not_null() & (pl.col("reason") != "input_outside_valid_range"))
    out = {}
    for h in ["ALL"] + list(sorted(d["horizon"].unique().to_list())):
        x = d if h == "ALL" else d.filter(pl.col("horizon") == h)
        if x.height < 20:
            continue
        w = T.event_weights(x)
        y, ph, p = x["y"].to_numpy(), x["p_hat"].to_numpy(), x["observed_price_at_signal"].to_numpy()
        e = {"n_obs": x.height}
        for name, fn in (("brier", brier), ("logloss", log_loss_terms)):
            r = ratio_summary(fn(ph, y) - fn(np.clip(p, 0.001, 0.999), y), w, x["event_id"].to_numpy(), B, 3)
            e[f"{name}_diff_model_minus_market"] = {k: r[k] for k in ("est", "lo", "hi", "p", "n_clusters")}
        out[h] = e
    return out


def split_summary(E_: pl.DataFrame, J: pl.DataFrame, splits) -> dict:
    out = {}
    for s in splits:
        e, j = E_.filter(pl.col("split") == s), J.filter(pl.col("split") == s)
        out[s] = {**P.rejection_table(j), "eligible": int(j.filter(pl.col("reason") != "input_outside_valid_range").filter(pl.col("reason") != "no_model_for_horizon").height),
                  "settled_accepted": e.height, "economics": P.event_summary(e)}
    return out


def region_split(E_: pl.DataFrame) -> dict:
    """H01 (intermediate prices) and H02 (high prices) are defined on the entry price of the held side."""
    mid = E_.filter((pl.col("assumed_ask") >= 0.15) & (pl.col("assumed_ask") < 0.85))
    hi = E_.filter((pl.col("assumed_ask") >= 0.85) & (pl.col("assumed_ask") <= 0.99))
    lo = E_.filter(pl.col("assumed_ask") < 0.15)
    out = {"H01_intermediate_0.15_0.85": P.event_summary(mid), "H02_high_0.85_0.99": P.event_summary(hi), "low_below_0.15": P.event_summary(lo)}
    if hi.height >= 25:      # stress: one in 25 accepted high-price contracts loses although the model expected a win
        z = hi["z"].to_numpy().copy()
        idx = np.arange(len(z)) % 25 == 0
        net = np.where(idx, 0.0 - hi["assumed_ask"].to_numpy() - hi["fee_cost"].to_numpy(), hi["net_pnl_per_share"].to_numpy())
        out["H02_stress_1_in_25_extra_loss"] = {"mean_net_per_share": float(net.mean()),
                                                "mean_net_per_share_unstressed": float(hi["net_pnl_per_share"].mean())}
    return out


def run_scenario(cfg: Config, costs: dict, bands: list, name: str, over: dict, regime: bool = False) -> tuple[pl.DataFrame, pl.DataFrame]:
    prm = {**PRIMARY, **over}
    if "flat_half_spread" in over:
        bands = [(0.0, 1.0, over["flat_half_spread"])]
    J = P.walk_forward(cfg, costs, bands, latency_s=prm["latency_s"], k=prm["k"], fee_mult=prm["fee_mult"], spread_mult=prm["spread_mult"],
                       regime=regime, legacy_v3=True)
    J = P.attach_outcomes(cfg, J)
    return J, P.economics(J)


# ---- step 2: development and validation (V2 data, purged walk-forward) -----------------------------------------
def development(cfg: Config, bands: list, B: int = 1000) -> dict:
    costs = cfg.prereg_v2["costs_for_sensitivity"]
    res = {"scenarios": {}, "kind": "v3_walk_forward_development_validation",
           "note": "V2 development and validation data, already seen. Pseudo out-of-sample (purged walk-forward). Not independent evidence."}
    store = D.SeriesStore(cfg)
    for name, over in {"primary": {}, **SENSITIVITY}.items():
        J, E_ = run_scenario(cfg, costs, bands, name, over)
        res["scenarios"][name] = {"params": {**PRIMARY, **over}, "by_split": split_summary(E_, J, ("development", "validation")),
                                  "predictive": predictive(J) if name == "primary" else None}
        if name == "primary":
            res["regions"] = {s: region_split(E_.filter(pl.col("split") == s)) for s in ("development", "validation")}
            M = P.manage(cfg, E_, store, costs, PRIMARY["latency_s"])
            res["management"] = {s: P.management_summary(M.filter(pl.col("split") == s), B=B) for s in ("development", "validation")}
            paths = PS.build_paths(E_, store)
            res["portfolio"] = {s: {str(cap): {pol: PS.simulate(E_.filter(pl.col("split") == s), M.filter(pl.col("split") == s), paths, cap, pol)
                                               for pol in ("M01", "M02", "M04")} for cap in (100, 500, 1000, 5000)} for s in ("development", "validation")}
            sd = power.event_sd(E_["net_per_dollar"].to_numpy(), E_["event_id"].to_numpy())
            res["power"] = {"event_sd_net_per_dollar": sd, "events_available": int(E_["event_id"].n_unique()), **power.plan(sd, float(E_["event_id"].n_unique()))}
            res["journal_path"] = str(write_journal(cfg, J, M, "development_validation"))
    # EM1 versus EM2 (rule: EM2 only if its incremental Brier gain CI lower bound is above zero)
    J2, _ = run_scenario(cfg, costs, bands, "em2", {}, regime=True)
    J1, _ = run_scenario(cfg, costs, bands, "em1", {}, regime=False)
    j = J1.select("market_id", "horizon", pl.col("p_hat").alias("p1"), "event_id", "y", "reason").join(
        J2.select("market_id", "horizon", pl.col("p_hat").alias("p2")), on=["market_id", "horizon"])
    j = j.filter(pl.col("p1").is_not_null() & pl.col("p2").is_not_null() & pl.col("y").is_not_null())
    w = T.event_weights(j)
    r = ratio_summary(brier(j["p2"].to_numpy(), j["y"].to_numpy()) - brier(j["p1"].to_numpy(), j["y"].to_numpy()), w, j["event_id"].to_numpy(), 2000, 4)
    res["em2_vs_em1"] = {"brier_diff_em2_minus_em1": {k: r[k] for k in ("est", "lo", "hi", "p", "n_clusters")}, "em2_selected": bool(r["hi"] < 0),
                         "rule": "EM2 replaces EM1 only if the 95% CI upper bound of (EM2 - EM1) Brier is below zero"}
    return res


def write_journal(cfg: Config, J: pl.DataFrame, M: pl.DataFrame | None, label: str) -> Path:
    """Operation-level audit journal: ONE JSON line per simulated opportunity, accepted or rejected, with management
    decisions attached. Stored locally (data/derived), never committed."""
    path = derived(cfg) / f"journal_{label}.jsonl"
    mg = {}
    if M is not None and M.height:
        for r in M.iter_rows(named=True):
            mg.setdefault((r["market_id"], r["horizon"], r["event_id"]), {})[r["policy"]] = {k: r[k] for k in ("pnl_per_share", "traded", "failed", "reason", "exit_t", "gap", "broke_even")}
    with path.open("w") as f:
        for r in J.iter_rows(named=True):
            r = dict(r)
            r["management"] = mg.get((r["market_id"], r["horizon"], r["event_id"]))
            r.pop("_updates_json", None)
            f.write(json.dumps(clean(r), default=str) + "\n")
    return path


# ---- step 3: freeze --------------------------------------------------------------------------------------------
def _power_inputs(cfg: Config) -> dict:
    """Training-based event SD of net P&L per dollar, from the development run (never from A2)."""
    f = derived(cfg) / "dev.json"
    if not f.exists():
        return {}
    d = json.loads(f.read_text())
    sd = (d.get("power") or {}).get("event_sd_net_per_dollar")
    return {"training_event_sd_net_per_dollar": sd, "source": "data/derived/v3/dev.json (development and validation splits only)"} if sd else {}


def freeze_candidate(cfg: Config, bands: list, embargo_days: int = 2, cutoff: str = "2026-10-01", revision: str = "r1") -> dict:
    import calendar
    import datetime as dt
    cut = int(dt.datetime.fromisoformat(cutoff).replace(tzinfo=dt.timezone.utc).timestamp())
    pool = P.load_pool(cfg, legacy_v3=True)
    bundle = P.train_bundle(pool, cut, embargo_days, legacy_v3=True)
    body = {"candidate": "V3-EM1-primary", "entry_model": bundle.state(), "k": PRIMARY["k"], "latency_s": PRIMARY["latency_s"],
            "fee_mult": PRIMARY["fee_mult"], "spread_mult": PRIMARY["spread_mult"], "half_spread_bands": bands,
            "decision_rule": "limit order: side chosen at t by EV at the decision ask, ceiling p_hat - k*se - fee; fill only if first accessible ask after latency <= ceiling",
            "training": {"source": "V2 development+validation observations", "outcome_known_before": cutoff, "embargo_days": embargo_days,
                         "n_rows_by_horizon": {h: m.n_train for h, m in bundle.models.items()}},
            "management_parameters": {"f_profit": 0.5, "scratch_activation": 0.25, "adverse_move_hedge": 0.10},
            "power_inputs": _power_inputs(cfg),
            "code_revision": revision,
            "fingerprint": fingerprint.fingerprint(cfg.root, [cfg.path("data", "processed", "priceset", "observations.parquet"),
                                                              cfg.path("data", "processed", "priceset_a2", "markets.parquet"),
                                                              cfg.path("data", "processed", "priceset_a2", "observations.parquet")],
                                                   [cfg.path("config", "preregistration_v3.yaml"), cfg.path("config", "preregistration_v2.yaml")],
                                                   bundle.state(), {"A2_window": cfg.prereg_v3["datasets"]["A2"]["scheduled_end_window"]})}
    return a2_gate.freeze(cfg, body)


# ---- step 4: A2 (independent) ---------------------------------------------------------------------------------
def a2_evaluate(cfg: Config, B: int = 1000) -> dict:
    doc = json.loads(cfg.path("experiments", "manifests", "frozen_v3_candidates.json").read_text())
    body = doc["body"]
    frozen = frozen_params(body)                                # refuses on drift BEFORE any outcome is opened
    bundle = Bundle.from_state(body["entry_model"])
    outcomes = a2_gate.read_outcomes(cfg, model_states=bundle.state())   # ledgered, one access per DATASET, fingerprints verified
    bands = [tuple(b) for b in body["half_spread_bands"]]
    costs = cfg.prereg_v2["costs_for_sensitivity"]
    from ..priceset.build import processed_dir
    obs = pl.read_parquet(processed_dir(cfg, "priceset_a2") / "observations.parquet").filter(pl.col("calib"))
    mk = pl.read_parquet(processed_dir(cfg, "priceset_a2") / "markets.parquet").select(pl.col("cid").alias("market_id"), "closed_ts")
    store = D.SeriesStore(cfg, "priceset_a2")
    o = outcomes.select(pl.col("cid").alias("market_id"), "y_first", "status")
    res = {"kind": "v3_independent_test_A2", "frozen_body_sha256": doc["body_sha256"], "n_observations": obs.height, "scenarios": {}}
    for name, over in {"primary": {}, **SENSITIVITY}.items():
        prm = {**frozen, **over}
        bnd = [(0.0, 1.0, over["flat_half_spread"])] if "flat_half_spread" in over else bands
        J = D.decide(obs, bundle, store, costs, prm["latency_s"], prm["k"], prm["fee_mult"], prm["spread_mult"], bnd, legacy_v3=True)
        ups = []
        by_cid = {}
        for r in obs.iter_rows(named=True):
            by_cid.setdefault(r["cid"], []).append(r)
        for r in J.iter_rows(named=True):
            ups.append(P.updates_for(r, bundle, by_cid) if r["accepted"] else [])
        J = J.with_columns(pl.Series("n_updates", [len(u) for u in ups]), pl.Series("_updates_json", [json.dumps(u) for u in ups]))
        J = J.join(o, on="market_id", how="left").join(mk, on="market_id", how="left").with_columns(pl.col("y_first").cast(pl.Float64).alias("y"))
        E_ = P.economics(J)
        res["scenarios"][name] = {"params": prm, "by_split": split_summary(E_.with_columns(pl.lit("a2").alias("split")), J.with_columns(pl.lit("a2").alias("split")), ("a2",)),
                                  "predictive": predictive(J) if name == "primary" else None}
        if name == "primary":
            res["regions"] = region_split(E_)
            mp = body["management_parameters"]
            M = P.manage(cfg, E_, store, costs, prm["latency_s"], f=mp["f_profit"], a=mp["scratch_activation"])
            res["management"] = P.management_summary(M)
            paths = PS.build_paths(E_, store)
            res["portfolio"] = {str(cap): {pol: PS.simulate(E_, M, paths, cap, pol) for pol in ("M01", "M02", "M04")} for cap in (100, 500, 1000, 5000)}
            sd = power.event_sd(E_["net_per_dollar"].to_numpy(), E_["event_id"].to_numpy()) if E_.height else float("nan")
            n_ev = float(E_["event_id"].n_unique()) if E_.height else 0.0
            tr = (body.get("power_inputs") or {}).get("training_event_sd_net_per_dollar")
            # V3.1: the preregistered power figure uses the TRAINING variance frozen in the manifest; the test variance is reported
            # separately and labelled retrospective (audit finding 10).
            res["power"] = power.training_based_plan(tr, n_ev) if tr else {"basis": "UNAVAILABLE_no_training_sd_in_manifest", "events_available": n_ev}
            res["power_retrospective"] = power.retrospective_plan(sd, n_ev) if E_.height else {}
            res["journal_path"] = str(write_journal(cfg, J.with_columns(pl.lit("a2").alias("split")), M, "a2"))
            res["calibration_of_market_price"] = leads_on(J)
    return res


def leads_on(J: pl.DataFrame) -> dict:
    """How the market price itself was calibrated in A2 in the lead cells (exploratory V2 leads, fresh events)."""
    from .leads import LEADS
    out = {}
    d = J.filter(pl.col("y").is_not_null())
    for name, (h, side, lo, hi) in LEADS.items():
        x = d.filter(pl.col("horizon") == h)
        q = x["observed_price_at_signal"].to_numpy() if side == "A" else 1 - x["observed_price_at_signal"].to_numpy()
        z = x["y"].to_numpy() if side == "A" else 1 - x["y"].to_numpy()
        m = T.region_mask(q, lo, hi)
        if m.sum() < 5:
            out[name] = {"n_obs": int(m.sum()), "status": "too_few"}
            continue
        w = (1.0 / x.select(pl.len().over("event_id").alias("n"))["n"].to_numpy())[m]
        from ..calibration.stats import event_level_binary
        r = event_level_binary(q[m], z[m], w, x.filter(pl.Series(m))["event_id"].to_numpy(), B=3000, seed=2)
        out[name] = {"n_obs": int(m.sum()), "n_events": r["n_clusters"], "diff_est": r["est"], "diff_lo": r["lo"], "diff_hi": r["hi"], "p": r["p"]}
    return out
