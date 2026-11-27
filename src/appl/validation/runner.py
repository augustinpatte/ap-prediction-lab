"""The campaign: run every pre-registered experiment, correct for multiplicity, apply the gates,
freeze candidates, and open the holdout only if the pre-registered rule allows it."""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

import numpy as np

from ..config import Config
from ..execution_simulation.fills import LIMIT, OK
from ..statistics import core as st
from ..strategies import models, related
from ..strategies.registry import FAMILIES, Columns, apply_variant, build_variants
from . import analyses, gates
from .dataset import Dataset, exec_params, execution_for, protected_dir
from .evaluate import build_control_pool, make_context, per_signal, score, subset
from .splits import Holdout, freeze

SPLITS = ("development", "validation")
def limitations_for(ds: Dataset) -> list[str]:
    """Only limitations that are true of THIS dataset."""
    common = [
        "Splits are ordered by event RESOLUTION time, so trading windows overlap between splits. Model "
        "training is purged; rules need no training.",
        "Historical fee schedule dates unknown: current rates assumed.",
        "Queue position, market impact on other participants and venue rejections are not modeled.",
    ]
    if ds.name.startswith("marketlens"):
        own = [
            "Vendor-selected sample of 7 showcase chapters between 2026-06-05 and 2026-09-10; not random.",
            "Validation (and final) splits contain only Counter-Strike matches from about one day.",
            "Taker orders reconstructed from same-millisecond fills.",
            "Book changes are stamped at the next trade, so effective execution delay exceeds nominal latency.",
            "Orders with a crossed pre-trade book match no rule.",
        ]
    else:
        own = ["Official-API adapter written from documentation and not yet validated against the live service.",
               "Block timestamps have one-second resolution."]
    if not ds.wallets:
        own.append("No wallet identifiers.")
    else:
        own.append("A wallet address is not a person; one actor may control many wallets.")
    if ds.store is None:
        own.append("No historical order books: fills are proxies and NOT executable. Preliminary signal study.")
    return own + common


class Campaign:
    def __init__(self, cfg: Config, ds: Dataset, progress=print):
        self.cfg, self.ds, self.log = cfg, ds, progress
        self.deadline = time.monotonic() + 60 * cfg.budgets.max_runtime_minutes
        models.N_THREADS = cfg.budgets.max_workers
        s = cfg.research["statistics"]
        self.B, self.P = s["bootstrap_resamples"], s["permutations"]
        sig = cfg.research["signals"]
        self.mid_range, self.cooldown = tuple(sig["mid_range"]), sig["cooldown_seconds"]
        self.F = Columns(ds.features)
        self.ctx = make_context(ds.features, ds.splits, ds.outcomes, cfg.execution.fee_rates)
        self.log(f"  execution table: {ds.features.height:,} orders x 2 directions ...")
        self.ex = execution_for(cfg, ds)
        self.pools = {s_: build_control_pool(self.ctx, self.ex, s_, self.mid_range) for s_ in SPLITS}
        self.dev_contribs: dict[str, tuple] = {}
        self.signals: dict[str, tuple] = {}

    def _check_runtime(self) -> None:
        if time.monotonic() > self.deadline:
            raise RuntimeError("runtime budget exceeded (budgets.max_runtime_minutes)")

    # ------------------------------------------------------------------
    def evaluate_signals(self, eid: str, rows, d, model_limit=None, full=False) -> dict:
        rec = per_signal(self.ctx, self.ex, rows, d, model_limit=model_limit)
        dev_mask = (rec["split"] == "development") & rec["live"] & ~np.isnan(rec["mid"])
        beta = None
        if dev_mask.sum() > 10:
            beta = st.fit_shift(st.logit(rec["mid"][dev_mask]), rec["d"][dev_mask].astype(float),
                                rec["y"][dev_mask], rec["weight"][dev_mask])
        out = {}
        seed = self.cfg.seed + (sum(map(ord, eid)) % 100_000)
        for split in SPLITS:
            sub = subset(rec, rec["split"] == split)
            out[split] = score(sub, self.pools[split], self.B, self.P, seed, shift_beta=beta, breakdowns=full)
            if split == "development":
                self.dev_contribs[eid] = st.cluster_sums(sub["net"], sub["cluster"], sub["weight"])
        if "probability" in out.get("development", {}):
            out["development"]["probability"]["note"] = "beta fitted on these rows: IN-SAMPLE"
        self.signals[eid] = (rows, d, model_limit)
        return out

    def rule_experiments(self) -> list[dict]:
        results = []
        full_for = {"S03-PRIMARY"}
        for v in build_variants():
            self._check_runtime()
            t0 = time.time()
            base = {"experiment_id": v.experiment_id, "family": v.family, "family_name": FAMILIES[v.family],
                    "hypothesis": v.hypothesis, "params": {**v.params, "cooldown_s": v.cooldown_s or self.cooldown,
                                                           "mid_range": list(self.mid_range)}}
            if "wallet" in v.requires and not self.ds.wallets:
                results.append({**base, "executed": False, "status": "INVALID_DATA",
                                "reason": "dataset has no wallet identifiers", "results": {}})
                continue
            if "book" in v.requires and self.ds.store is None:
                results.append({**base, "executed": False, "status": "INVALID_DATA",
                                "reason": "dataset has no historical order books", "results": {}})
                continue
            rows, d = apply_variant(v, self.F, self.mid_range, self.cooldown)
            res = self.evaluate_signals(v.experiment_id, rows, d, full=v.experiment_id in full_for)
            results.append({**base, "executed": True, "results": res, "seconds": round(time.time() - t0, 2)})
        return results

    def model_experiments(self) -> list[dict]:
        F, ctx = self.F, self.ctx
        mid = ctx.mid_pre
        grid = np.flatnonzero((F["is_grid"] > 0) & (mid >= self.mid_range[0]) & (mid <= self.mid_range[1])
                              & np.isin(ctx.split, SPLITS))
        self.grid = grid
        X = models.design_matrix(F)
        results = []
        for family, name, kind, cols, params in models.SPECS:
            self._check_runtime()
            t0 = time.time()
            eid = f"{family}-{name}"
            pred = models.out_of_sample_predictions(kind, params, cols, X, ctx, grid, self.cfg.seed)
            have = ~np.isnan(pred)
            weights = st.causal_weights(ctx.cluster[grid])
            predictive = {}
            for split in SPLITS:
                m = have & (ctx.split[grid] == split) & ~np.isnan(ctx.y[grid])
                if m.sum() < 10:
                    continue
                rows = grid[m]
                y, p, base = ctx.y[rows], pred[m], mid[rows]
                cl, w = ctx.cluster[rows], weights[m]
                entry = {"n": int(m.sum()), "out_of_sample": True,
                         "brier_model": float(np.average(st.brier(p, y), weights=w)),
                         "brier_market": float(np.average(st.brier(base, y), weights=w)),
                         "logloss_model": float(np.average(st.log_loss_terms(p, y), weights=w)),
                         "logloss_market": float(np.average(st.log_loss_terms(base, y), weights=w)),
                         "ece_model": st.ece(st.reliability(p, y, w)), "ece_market": st.ece(st.reliability(base, y, w)),
                         "accuracy_model": float(np.average((p > 0.5) == (y == 1), weights=w))}
                for label, ref in (("vs_mid_at_t0", base), ("vs_mid_at_execution", self.ex["exec_mid"][rows])):
                    diff = st.brier(ref, y) - st.brier(p, y)  # positive = model better
                    _, s, ww = st.cluster_sums(diff, cl, w)
                    if s.size:
                        lo, hi = st.ratio_bootstrap_ci(s, ww, self.B, self.cfg.seed)
                        entry[f"brier_improvement_{label}"] = {
                            "mean": float(s.sum() / ww.sum()), "ci": [lo, hi],
                            "p": st.sign_flip_pvalue(s, self.P, self.cfg.seed, "greater"), "clusters": int(s.size)}
                predictive[split] = entry
            edge = np.where(have, pred - mid[grid], 0.0)
            take = np.abs(edge) >= models.EDGE_THRESHOLD
            rows = grid[take]
            d = np.where(edge[take] > 0, 1, -1).astype(np.int8)
            token_model = np.where(d == 1, pred[take], 1 - pred[take])
            res = self.evaluate_signals(eid, rows, d, model_limit=token_model - 0.01)
            results.append({"experiment_id": eid, "family": family, "family_name": FAMILIES[family],
                            "hypothesis": f"{kind} model on {', '.join(cols)} improves on the market probability",
                            "params": {"kind": kind, "features": list(cols), **params,
                                       "edge_threshold": models.EDGE_THRESHOLD},
                            "executed": True, "results": res, "predictive": predictive,
                            "seconds": round(time.time() - t0, 2)})
            self.log(f"    {eid} done")
        return results

    def related_experiments(self) -> list[dict]:
        groups = related.qualifying_groups(self.ds.markets)
        meta = {r["market_id"]: r for r in self.ds.markets.iter_rows(named=True)}
        split_of = dict(self.ds.splits.select("market_id", "split").iter_rows())
        outcome = {r["market_id"]: (r["y"], r["resolved_ms"]) for r in self.ds.outcomes.iter_rows(named=True)
                   if r["y"] is not None}
        p = exec_params(self.cfg)
        results = []
        for side, margin in related.VARIANTS:
            eid = f"S18-{side}-m{int(margin * 100)}"
            base = {"experiment_id": eid, "family": "S18", "family_name": FAMILIES["S18"],
                    "hypothesis": f"Exhaustive bucket sets deviate from 1 by more than {margin} and can be captured",
                    "params": {"side": side, "margin": margin, "basket_shares": 10}}
            if self.ds.store is None or not groups:
                results.append({**base, "executed": False, "status": "INVALID_DATA",
                                "reason": "needs order books and a qualifying exhaustive market group",
                                "results": {}})
                continue
            t0 = time.time()
            per_split: dict[str, list] = {s: [] for s in SPLITS}
            detected = {s: 0 for s in SPLITS}
            for gid, legs in sorted(groups.items()):
                s = split_of[legs[0]]
                if s not in SPLITS or not all(m in outcome for m in legs) or not all(m in self.ds.store.m for m in legs):
                    continue
                rate = self.cfg.execution.fee_rates.get(meta[legs[0]]["category"], 0.05)
                for t in related.detect(self.ds.store, legs, side, margin):
                    detected[s] += 1
                    b = related.simulate_basket(self.ds.store, legs, side, t, outcome, rate, p)
                    if b:
                        per_split[s].append((meta[legs[0]]["cluster_id"], b))
            res = {}
            for s in SPLITS:
                items = per_split[s]
                cl = np.array([c for c, _ in items], dtype=object)
                vals = np.array([b["net_per_basket_share"] for _, b in items], dtype=float)
                w = st.causal_weights(cl) if len(items) else np.array([])
                u, S, W = st.cluster_sums(vals, cl, w) if len(items) else (np.array([]),) * 3
                lo, hi = st.ratio_bootstrap_ci(S, W, self.B, self.cfg.seed) if len(u) else (np.nan, np.nan)
                res[s] = {"n_signals": detected[s], "n_filled": len(items),
                          "complete_baskets": int(sum(b["complete"] for _, b in items)),
                          "gross": {"mean": None, "ci": [None, None], "p": None, "clusters": 0},
                          "net": {"mean": float(S.sum() / W.sum()) if len(u) else None,
                                  "ci": [None if lo != lo else lo, None if hi != hi else hi],
                                  "p": st.sign_flip_pvalue(S, self.P, self.cfg.seed, "greater") if len(u) > 1 else None,
                                  "clusters": int(len(u))}}
                if s == "development":
                    self.dev_contribs[eid] = (u, S, W)
            results.append({**base, "executed": True, "results": res, "seconds": round(time.time() - t0, 2)})
        return results

    # ------------------------------------------------------------------
    def correct_and_classify(self, experiments: list[dict]) -> None:
        for split in SPLITS:
            for metric in ("gross", "net"):
                ps = [((e["results"].get(split) or {}).get(metric) or {}).get("p") if e["executed"] else None
                      for e in experiments]
                q = st.benjamini_hochberg([np.nan if p is None else p for p in ps])
                for e, qv in zip(experiments, q):
                    if e["executed"]:
                        e.setdefault("q", {})[f"{split}_{metric}"] = None if qv != qv else float(qv)
        for e in experiments:
            if not e["executed"]:
                continue
            e["status"], e["reason"] = gates.classify(
                e["results"].get("development"), e["results"].get("validation"),
                e["q"].get("development_net"), self.cfg.research["statistics"], self.cfg.prereg)

    def final_holdout(self, experiments: list[dict], run_id: str) -> dict:
        limit = self.cfg.prereg["candidate_selection"]["max_candidates"]
        cands = [e for e in experiments if gates.is_candidate(e.get("status", ""))]
        cands.sort(key=lambda e: -e["results"]["validation"]["net"]["mean"])
        frozen = [{"experiment_id": e["experiment_id"], "params": e["params"]} for e in cands[:limit]]
        name = "frozen_candidates.json" if self.ds.name == "marketlens" else f"frozen_candidates_{self.ds.name}.json"
        path = self.cfg.path("experiments", "manifests", name)
        suffix = "" if self.ds.name == "marketlens" else f"_{self.ds.name}"
        holdout = Holdout(protected_dir(self.cfg, self.ds.name),
                          self.cfg.path("experiments", f"holdout_ledger{suffix}.jsonl"))
        if holdout.accesses():
            return {"opened": True, "status": "ALREADY_USED: no longer a protected test set; not re-read",
                    "accesses": holdout.accesses()}
        freeze(frozen, path, {"run_id": run_id, "dataset_version": self.ds.manifest["dataset_version"],
                              "config_hash": self.cfg.config_hash()})
        if not frozen:
            return {"opened": False, "status": "SEALED", "candidates": [],
                    "reason": "no candidate passed development and validation; holdout kept unopened by rule"}
        final = holdout.release(path, self.ds.manifest["holdout_sha256"])
        ctx = make_context(self.ds.features, self.ds.splits, final, self.cfg.execution.fee_rates,
                           allowed_splits=("final",))
        pool = build_control_pool(ctx, self.ex, "final", self.mid_range)
        out = {}
        for c in frozen:
            rows, d, limit_ = self.signals[c["experiment_id"]]
            if limit_ is not None:
                out[c["experiment_id"]] = {"note": "model candidates need refit rules; not evaluated automatically"}
                continue
            rec = per_signal(ctx, self.ex, rows, d)
            out[c["experiment_id"]] = score(subset(rec, rec["split"] == "final"), pool, self.B, self.P, self.cfg.seed)
        return {"opened": True, "status": "OPENED_ONCE", "candidates": frozen, "results": out}

    def run(self) -> dict:
        t_start = time.time()
        run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        self.log("  rule-based experiments ...")
        experiments = self.rule_experiments()
        self.log("  model experiments (S19, S20) ...")
        experiments += self.model_experiments()
        self.log("  related-market experiments (S18) ...")
        experiments += self.related_experiments()
        executed = [e for e in experiments if e["executed"]]
        if len(executed) > self.cfg.budgets.max_experiments:
            raise RuntimeError("experiment budget exceeded")
        self.correct_and_classify(experiments)
        self.log("  primary 2x2, calibration, overfitting diagnostics ...")
        primary = analyses.two_by_two(self.ctx, self.ex, self.F, self.cfg.prereg, self.cooldown, self.mid_range,
                                      self.B, self.cfg.seed)
        calibration = analyses.calibration_study(self.ctx, self.grid)
        dev = self.ds.splits.filter(self.ds.splits["split"] == "development")["cluster_id"].unique().to_list()
        first = {}
        for c, t in zip(self.ctx.cluster, self.ctx.t):
            first.setdefault(c, t)
        order = sorted(dev, key=lambda c: (first.get(c, 0), c))
        overfit = analyses.overfitting_diagnostics(self.dev_contribs, order,
                                                   self.cfg.research["statistics"]["min_clusters_conclusive"])
        return {
            "run_id": run_id, "dataset": self.ds.name, "data_classification": self.ds.classification,
            "dataset_version": self.ds.manifest["dataset_version"], "feature_version": self.ds.feature_version,
            "config_hash": self.cfg.config_hash(), "seed": self.cfg.seed,
            "split_manifest": self.ds.manifest, "wallets_available": self.ds.wallets,
            "execution_assumptions": self.cfg.execution.model_dump(),
            "experiments": experiments, "primary_two_by_two": primary, "calibration": calibration,
            "overfitting": overfit, "holdout": {"opened": False, "status": "NOT_YET_EVALUATED"},
            "limitations": limitations_for(self.ds),
            "runtime_seconds": round(time.time() - t_start, 1),
        }


def clean(obj):
    """JSON-safe copy: NaN/inf become null, numpy scalars become Python scalars."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if isinstance(obj, (np.floating, float)):
        return None if not np.isfinite(obj) else float(obj)
    if isinstance(obj, np.integer):
        return int(obj)
    if isinstance(obj, np.bool_):
        return bool(obj)
    return obj


def save(cfg: Config, result: dict) -> None:
    out = cfg.path("experiments", "results")
    out.mkdir(parents=True, exist_ok=True)
    result = clean(result)
    suffix = "" if result["dataset"] == "marketlens" else f"_{result['dataset']}"
    (out / f"campaign{suffix}.json").write_text(json.dumps(result, indent=1))
    train = result["split_manifest"]["splits"]
    with (out / f"registry{suffix}.jsonl").open("a") as f:  # append-only: failures are never deleted
        for e in result["experiments"]:
            f.write(json.dumps({
                "run_id": result["run_id"], "dataset_version": result["dataset_version"],
                "feature_version": result["feature_version"], "config_hash": result["config_hash"],
                "seed": result["seed"], "experiment_id": e["experiment_id"], "family": e["family"],
                "hypothesis": e["hypothesis"], "params": e["params"], "executed": e["executed"],
                "training_period": train["development"], "validation_period": train["validation"],
                "execution_assumptions": result["execution_assumptions"]["base"],
                "n_observations": {s: (e["results"].get(s) or {}).get("n_signals") for s in SPLITS},
                "results": {s: {k: (e["results"].get(s) or {}).get(k) for k in
                                ("n_filled", "gross", "net", "after_fee_mid", "after_exec", "vs_matched_control")}
                            for s in SPLITS},
                "q": e.get("q"), "seconds": e.get("seconds"), "status": e["status"], "reason": e["reason"],
                "limitations": result["limitations"]}) + "\n")
