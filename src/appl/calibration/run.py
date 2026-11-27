"""Calibration campaign (families C1 to C5 of config/preregistration_v2.yaml).

Development and validation only. The sealed final period is never loaded. Every experiment is appended to
experiments/results/registry.jsonl (campaign "V2"), including failures and under-powered cells.
"""
from __future__ import annotations

import json
import time

import numpy as np
import polars as pl

from ..priceset.build import processed_dir
from ..statistics.core import benjamini_hochberg, brier, log_loss_terms
from ..validation.cal_outcomes import join_outcomes
from . import models as M
from . import tables as T
from .observations import HORIZONS
from .stats import contrast_summary, ratio_summary

SPLITS = ("development", "validation")
SECOND_TIER = ("7d", "72h", "24h")


class Campaign:
    def __init__(self, cfg, B: int = 2000):
        self.cfg, self.B = cfg, B
        self.p2 = cfg.prereg_v2
        self.costs = self.p2["costs_for_sensitivity"]
        self.min_cl = {k: v.get("min_clusters", 30) for k, v in self.p2["experiment_families"].items()
                       if isinstance(v, dict)}
        obs = pl.read_parquet(processed_dir(cfg) / "observations.parquet")
        obs, self.outcome_counts = join_outcomes(cfg, obs)
        assert set(obs["split"].unique().to_list()) <= set(SPLITS), "final-period rows reached the research path"
        self.all_obs = obs
        self.obs = obs.filter(pl.col("calib"))
        self.records: list[dict] = []

    # -- helpers --------------------------------------------------------------------------------------
    def split(self, df, name):
        return df.filter(pl.col("split") == name)

    def add(self, eid, family, hypothesis, params, results, min_clusters=None, eval_split="development"):
        """eval_split: the split whose cluster count decides eligibility. Models fitted on development and
        evaluated on validation (C5) have NO development result by design, so they are judged on validation
        (V3 correction of audit defect A)."""
        mc = min_clusters or self.min_cl.get(family, 30)
        n_ev = (results.get(eval_split) or {}).get("diff_n_clusters", 0) or 0
        status = "executed" if n_ev >= mc else "insufficient_clusters"
        self.records.append({"experiment_id": eid, "family": family, "hypothesis": hypothesis, "params": params,
                             "results": results, "status": status, "min_clusters": mc})

    # -- families -------------------------------------------------------------------------------------
    def c1_cells(self):
        for h in HORIZONS:
            for side in ("A", "B"):
                for lvl, (lo, hi) in zip(T.LEVELS, zip(T.EDGES[:-1], T.EDGES[1:])):
                    res = {s: T.region_table(self.split(self.obs, s), h, side, lo, hi, self.costs, self.B, 1)
                           for s in SPLITS}
                    self.add(f"C1|{h}|{lvl:.2f}|{side}", "C1_cells",
                             f"At {h}, contract side {side} priced near {lvl:.0%} resolves at a frequency different from its price",
                             {"horizon": h, "level": lvl, "lo": lo, "hi": hi, "side": side}, res)

    def c2_category(self):
        cats = sorted(self.obs["category"].unique().to_list())
        for h in SECOND_TIER:
            for reg, (lo, hi) in T.COARSE.items():
                for c in cats:
                    res = {s: T.region_table(self.split(self.obs, s).filter(pl.col("category") == c), h, "A", lo, hi,
                                             self.costs, self.B, 2) for s in SPLITS}
                    self.add(f"C2|{h}|{reg}|{c}", "C2_category",
                             f"At {h}, {c} contracts in region {reg} are miscalibrated",
                             {"horizon": h, "region": reg, "category": c, "lo": lo, "hi": hi}, res)

    def c3_drift(self):
        months = sorted(self.obs["month"].unique().to_list())
        idx = {m: i for i, m in enumerate(months)}
        for h in SECOND_TIER:
            for reg, (lo, hi) in T.COARSE.items():
                res = {}
                for s in SPLITS:
                    d = self.split(self.obs, s).filter(pl.col("horizon") == h)
                    w = T.event_weights(d)
                    v = T.contract_view(d, "A").with_columns(pl.Series("_w", w))
                    v = v.filter(pl.Series(T.region_mask(v["q"].to_numpy(), lo, hi)))
                    if v.height < 10:
                        res[s] = {"diff_n_clusters": 0, "n_obs": v.height}
                        continue
                    x = np.array([idx[m] for m in v["month"].to_list()], float)
                    x -= np.average(x, weights=v["_w"].to_numpy())
                    keep = np.abs(x) > 1e-9
                    d_i = (v["z"].to_numpy() - v["q"].to_numpy())[keep]
                    r = ratio_summary(d_i / x[keep], v["_w"].to_numpy()[keep] * x[keep] ** 2,
                                      v["event_id"].to_numpy()[keep], self.B, 3)
                    res[s] = {"n_obs": int(keep.sum()), **{f"diff_{k}": r[k] for k in ("n_clusters", "est", "lo", "hi", "se", "p")},
                              "unit": "change in calibration difference per month index"}
                self.add(f"C3|{h}|{reg}", "C3_drift", f"At {h}, the calibration difference of {reg} drifts across months",
                         {"horizon": h, "region": reg}, res, 20)

    def regime_labels(self):
        """Quadrant labels. Cut points are DEVELOPMENT medians within (horizon, coarse region), then frozen."""
        out = {}
        dev = self.split(self.obs, "development")
        for h in SECOND_TIER:
            for reg, (lo, hi) in T.COARSE.items():
                d = dev.filter((pl.col("horizon") == h) & pl.col("vol_72h").is_not_null() & pl.col("actfrac_72h").is_not_null())
                d = d.filter(pl.Series(T.region_mask(d["p"].to_numpy(), lo, hi)))
                out[(h, reg)] = (float(d["vol_72h"].median()), float(d["actfrac_72h"].median())) if d.height >= 30 else None
        return out

    def c4_regimes(self):
        cuts = self.regime_labels()
        self.cuts = {f"{h}|{r}": v for (h, r), v in cuts.items()}
        for h in SECOND_TIER:
            for reg, (lo, hi) in T.COARSE.items():
                cut = cuts[(h, reg)]
                if cut is None:
                    continue
                parts, results = {}, {}
                for s in SPLITS:
                    d = self.split(self.obs, s).filter((pl.col("horizon") == h) & pl.col("vol_72h").is_not_null()
                                                       & pl.col("actfrac_72h").is_not_null())
                    w = T.event_weights(d)
                    v = T.contract_view(d, "A").with_columns(pl.Series("_w", w))
                    v = v.filter(pl.Series(T.region_mask(v["q"].to_numpy(), lo, hi)))
                    hv, ha = v["vol_72h"].to_numpy() >= cut[0], v["actfrac_72h"].to_numpy() >= cut[1]
                    quad = {"low_act_low_vol": ~ha & ~hv, "low_act_high_vol": ~ha & hv,
                            "high_act_low_vol": ha & ~hv, "high_act_high_vol": ha & hv}
                    parts[s] = {}
                    for qn, m in quad.items():
                        sub = v.filter(pl.Series(m))
                        parts[s][qn] = (sub["z"].to_numpy() - sub["q"].to_numpy(), sub["_w"].to_numpy(), sub["event_id"].to_numpy())
                        results.setdefault(qn, {})[s] = T.cell_stats(sub, sub["_w"].to_numpy(), self.costs, self.B, 4)
                for qn, res in results.items():
                    self.add(f"C4|{h}|{reg}|{qn}", "C4_regimes",
                             f"At {h}, {reg} contracts in regime {qn} are miscalibrated",
                             {"horizon": h, "region": reg, "quadrant": qn, "vol_cut": cut[0], "act_cut": cut[1]}, res)
                inter = {}
                for s in SPLITS:
                    p = parts[s]
                    if any(len(p[q][0]) < 5 for q in p):
                        inter[s] = {"diff_n_clusters": 0}
                        continue
                    r = contrast_summary({q: p[q] for q in p}, {"low_act_high_vol": 1, "low_act_low_vol": -1,
                                                              "high_act_high_vol": -1, "high_act_low_vol": 1}, self.B, 5)
                    inter[s] = {"diff_n_clusters": r["n_clusters"], "diff_est": r["est"], "diff_lo": r["lo"],
                                "diff_hi": r["hi"], "diff_se": r["se"], "diff_p": r["p"],
                                "meaning": "(low-act high-vol minus low-vol) minus (high-act high-vol minus low-vol)"}
                self.add(f"C4|{h}|{reg}|interaction", "C4_regimes",
                         f"At {h}, the volatility effect on calibration differs by activity level in region {reg}",
                         {"horizon": h, "region": reg}, inter)

    def c5_models(self):
        self.model_fits = {}
        for h in HORIZONS:
            dev = self.split(self.obs, "development").filter(pl.col("horizon") == h)
            val = self.split(self.obs, "validation").filter(pl.col("horizon") == h)
            if dev.height < 50 or val.height < 20:
                continue
            wd, wv = T.event_weights(dev), T.event_weights(val)
            yv, pv = val["y"].to_numpy(), val["p"].to_numpy()
            base = M.Identity().predict(val)
            for name in ("logistic", "isotonic", "hierarchical", "regime"):
                mdl = M.MODELS[name]().fit(dev, wd)
                ph = mdl.predict(val)
                res = {}
                for metric, fn in (("brier", brier), ("logloss", log_loss_terms)):
                    d_i = fn(ph, yv) - fn(base, yv)       # negative = model better than the market price
                    r = ratio_summary(d_i, wv, val["event_id"].to_numpy(), self.B, 6)
                    res[metric] = {k: r[k] for k in ("est", "lo", "hi", "p", "n_clusters")}
                self.model_fits[f"{h}|{name}"] = getattr(mdl, "beta", None) if name != "isotonic" else "isotonic"
                self.add(f"C5|{h}|{name}", "C5_models",
                         f"At {h}, the {name} recalibration beats the market price out of sample",
                         {"horizon": h, "model": name, "fit_on": "development", "evaluated_on": "validation",
                          "n_dev_obs": dev.height, "n_val_obs": val.height},
                         {"validation": {"diff_n_clusters": res["brier"]["n_clusters"], "diff_est": res["brier"]["est"],
                                         "diff_lo": res["brier"]["lo"], "diff_hi": res["brier"]["hi"],
                                         "diff_p": res["brier"]["p"], "brier_diff": res["brier"],
                                         "logloss_diff": res["logloss"], "lower_is_better": True}},
                         min_clusters=20, eval_split="validation")

    def primary(self):
        """C1-P1 and its sensitivity variants, identical code path."""
        out = {}
        variants = {"primary_calibration_subset_weighted": self.obs}
        for name, df in variants.items():
            out[name] = {s: T.region_table(self.split(df, s), "72h", "A", 0.875, 0.925, self.costs, self.B, 1)
                         for s in SPLITS}
        # unweighted
        un = {}
        for s in SPLITS:
            d = self.split(self.obs, s).filter(pl.col("horizon") == "72h")
            v = T.contract_view(d, "A")
            v = v.filter(pl.Series(T.region_mask(v["q"].to_numpy(), 0.875, 0.925)))
            un[s] = T.cell_stats(v, np.ones(v.height), self.costs, self.B, 1)
        out["unweighted"] = un
        one = {}
        for s in SPLITS:
            d = self.split(self.obs, s).filter(pl.col("horizon") == "72h").sort("cid")
            d = d.group_by("event_id", maintain_order=True).first()    # first market by id order within event
            v = T.contract_view(d, "A")
            v = v.filter(pl.Series(T.region_mask(v["q"].to_numpy(), 0.875, 0.925)))
            one[s] = T.cell_stats(v, np.ones(v.height), self.costs, self.B, 1)
        out["one_market_per_event"] = one
        # all sampled markets (daily and fine series, whichever is finest), not only the calibration subset
        allm = {s: T.region_table(self.split(self.all_obs, s), "72h", "A", 0.875, 0.925, self.costs, self.B, 1)
                for s in SPLITS}
        out["all_sampled_markets"] = allm
        # price staleness and extreme-state flags
        out["excluding_stale_or_extreme"] = {
            s: T.region_table(self.split(self.obs, s).filter(~pl.col("stale24").fill_null(False)
                                                             & ~pl.col("extreme_stable").fill_null(False)),
                              "72h", "A", 0.875, 0.925, self.costs, self.B, 1) for s in SPLITS}
        return out

    def curves(self):
        """Reliability points by category and horizon (development and validation shown separately)."""
        rows = []
        for s in SPLITS:
            for h in HORIZONS:
                d = self.split(self.obs, s).filter(pl.col("horizon") == h)
                if d.height == 0:
                    continue
                w = T.event_weights(d)
                v = T.contract_view(d, "A").with_columns(pl.Series("_w", w))
                for cat in [None] + sorted(d["category"].unique().to_list()):
                    vc = v if cat is None else v.filter(pl.col("category") == cat)
                    q, z, ww = vc["q"].to_numpy(), vc["z"].to_numpy(), vc["_w"].to_numpy()
                    for lvl, (lo, hi) in zip(T.LEVELS, zip(T.EDGES[:-1], T.EDGES[1:])):
                        m = T.region_mask(q, lo, hi)
                        if m.sum() == 0:
                            continue
                        rows.append({"split": s, "horizon": h, "category": cat or "ALL", "level": lvl,
                                     "n": int(m.sum()), "clusters": int(len(np.unique(vc["event_id"].to_numpy()[m]))),
                                     "mean_q": float((ww[m] * q[m]).sum() / ww[m].sum()),
                                     "freq": float((ww[m] * z[m]).sum() / ww[m].sum())})
        return rows

    # -- multiplicity and candidates -------------------------------------------------------------------
    def multiplicity(self):
        for s in SPLITS:
            ids, ps = [], []
            for r in self.records:
                if r["status"] != "executed":
                    continue
                c = r["results"].get(s) or {}
                p = c.get("diff_p")
                if p is not None and np.isfinite(p):
                    ids.append(r["experiment_id"]), ps.append(p)
            q = benjamini_hochberg(np.array(ps)) if ps else np.array([])
            qmap = dict(zip(ids, q.tolist()))
            for r in self.records:
                r.setdefault("q", {})[s] = qmap.get(r["experiment_id"])

    def candidates(self):
        cands = []
        for r in self.records:
            if r["family"] != "C1_cells" or r["status"] != "executed":
                continue
            dev, val = r["results"]["development"], r["results"]["validation"]
            q = r["q"]["development"]
            if q is None or q >= self.p2["multiple_testing"]["fdr_q"] or not np.isfinite(dev["diff_est"]):
                continue
            direction = "buy" if dev["diff_est"] > 0 else "complement"
            net_key = "net_buy" if direction == "buy" else "net_complement"
            dev_net = dev[net_key]["est"]
            if dev_net <= 0 or dev["diff_n_clusters"] < 30:
                continue
            sign_ok = np.sign(val.get("diff_est", np.nan)) == np.sign(dev["diff_est"])
            ok_val = (sign_ok and (val.get("diff_p") or 1) < 0.05 and (val.get(net_key) or {}).get("est", -1) > 0
                      and val.get("diff_n_clusters", 0) >= 20)
            cands.append({"experiment_id": r["experiment_id"], "direction": direction, "dev_q": q,
                          "dev_net": dev_net, "val_net": (val.get(net_key) or {}).get("est"),
                          "val_p": val.get("diff_p"), "passes_validation": bool(ok_val)})
        return cands

    def run(self) -> dict:
        t0 = time.time()
        self.c1_cells(), self.c2_category(), self.c3_drift(), self.c4_regimes(), self.c5_models()
        prim = self.primary()
        self.multiplicity()
        cands = self.candidates()
        return {"run_id": time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()), "prereg_v2_hash": self.cfg.prereg_v2_hash,
                "seed": self.cfg.seed, "outcome_status_counts": self.outcome_counts,
                "n_obs_by_split_horizon": {f"{s}|{h}": int(self.split(self.obs, s).filter(pl.col("horizon") == h).height)
                                           for s in SPLITS for h in HORIZONS},
                "primary_C1_P1": prim, "records": self.records, "candidates": cands,
                "frozen_candidates_passing_both": [c for c in cands if c["passes_validation"]],
                "regime_cuts_development": self.cuts, "curves": self.curves(),
                "model_parameters": {k: (None if v is None else (v.tolist() if hasattr(v, "tolist") else v))
                                     for k, v in self.model_fits.items()},
                "runtime_seconds": round(time.time() - t0, 1)}


def save(cfg, result: dict) -> None:
    from ..validation.runner import clean
    out = cfg.path("experiments", "results")
    out.mkdir(parents=True, exist_ok=True)
    result = clean(result)
    (out / "v2_calibration.json").write_text(json.dumps(result, indent=1))
    with (out / "registry.jsonl").open("a") as f:        # append-only: failures are never deleted
        for r in result["records"]:
            f.write(json.dumps({"campaign": "V2", "run_id": result["run_id"], "prereg_v2_hash": result["prereg_v2_hash"],
                                "seed": result["seed"], "experiment_id": r["experiment_id"], "family": r["family"],
                                "hypothesis": r["hypothesis"], "params": r["params"], "status": r["status"],
                                "q": r.get("q"), "results": {s: {k: v for k, v in (c or {}).items() if k != "cost_grid"}
                                                              for s, c in r["results"].items()}}) + "\n")
