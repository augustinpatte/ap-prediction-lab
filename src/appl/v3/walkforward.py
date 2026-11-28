"""Purged walk-forward re-evaluation of the V2 recalibration models (audit defect C).

V2 split by SCHEDULED event end and trained every validation prediction on all development rows. A validation
decision is made at t = E - horizon (up to 30 days before E), so a development row whose outcome was only known
after t was used in the past of that decision. Here a training row is allowed only if its outcome was KNOWN
strictly before the decision block starts:

    known_ts(row) = closed_ts(market) + embargo        (closed_ts: when the market stopped trading)

ASSUMPTION (labelled): the market close time is the earliest moment the outcome was publicly knowable. Official
settlement can lag it. The embargo grid (0, 2, 7 days) is a sensitivity for that lag. closed_ts is the value in
the latest Gamma metadata, not a historical snapshot; it cannot be reconstructed point in time (disclosed).

Folds are weekly decision blocks. Training pool = every non-final observation, development or validation, whose
outcome was known before the block. Whole events are never split across train and test because a row enters
the pool only when ITS market is closed, and the event cluster is the inference unit in the test.
"""
from __future__ import annotations

import json
import time

import numpy as np
import polars as pl

from ..calibration import models as M
from ..calibration import tables as T
from ..calibration.observations import HORIZONS
from ..calibration.stats import ratio_summary
from ..priceset.build import processed_dir
from ..statistics.core import brier, log_loss_terms
from ..validation.cal_outcomes import join_outcomes

WEEK = 7 * 86400
EMBARGO_DAYS = (0, 2, 7)


def load(cfg, *, legacy_v3: bool = False) -> pl.DataFrame:
    obs = pl.read_parquet(processed_dir(cfg) / "observations.parquet")
    obs, _ = join_outcomes(cfg, obs.filter(pl.col("calib")))
    mk = pl.read_parquet(processed_dir(cfg) / "markets.parquet")
    if not legacy_v3 and 'outcome_known_ts' in mk.columns:
        if 'outcome_known_source' not in mk.columns:
            raise ValueError('outcome_known_source is required for embedded outcome timestamps')
        mk = mk.with_columns(pl.when(pl.col('outcome_known_source').is_not_null() &
                                     (pl.col('outcome_known_source').str.strip_chars() != ''))
                             .then(pl.col('outcome_known_ts')).otherwise(None).alias('outcome_known_ts'))
    availability = processed_dir(cfg) / "outcome_availability.parquet"
    if "outcome_known_ts" not in mk.columns and availability.exists():
        times = pl.read_parquet(availability)
        if not {"cid", "outcome_known_ts", "source"} <= set(times.columns):
            raise ValueError("outcome availability requires cid, outcome_known_ts and source")
        if times.select(pl.col("cid").is_duplicated().any()).item():
            raise ValueError("ambiguous outcome availability: duplicate market IDs")
        times = times.with_columns(pl.when(pl.col("source").is_not_null() & (pl.col("source").str.strip_chars() != ""))
                                   .then(pl.col("outcome_known_ts")).otherwise(None).alias("outcome_known_ts"))
        mk = mk.join(times.select("cid", "outcome_known_ts"), on="cid", how="left")
    if not legacy_v3 and "outcome_known_ts" not in mk.columns:
        raise ValueError("outcome_known_ts is required in markets.parquet; market closure does not establish outcome availability")
    mk = mk.select([c for c in ("cid", "closed_ts", "outcome_known_ts") if c in mk.columns])
    if "outcome_known_ts" in mk.columns:
        mk = mk.with_columns(pl.col("outcome_known_ts").cast(pl.Float64, strict=False))
        mk = mk.with_columns(pl.when(pl.col("outcome_known_ts").is_finite() &
                                      (pl.col("outcome_known_ts") > 0) & (pl.col("outcome_known_ts") < 10_000_000_000) &
                                      (pl.col("closed_ts").is_null() | (pl.col("outcome_known_ts") >= pl.col("closed_ts"))))
                             .then(pl.col("outcome_known_ts")).otherwise(None).alias("outcome_known_ts"))
    obs = obs.join(mk, on="cid", how="left")
    assert set(obs["split"].unique().to_list()) <= {"development", "validation"}, "final-period rows reached research"
    return obs


def leakage_audit(obs: pl.DataFrame) -> dict:
    """How much V2's training set contained outcomes not yet known at the validation decision time."""
    out = {}
    for h in HORIZONS:
        d = obs.filter(pl.col("horizon") == h)
        dev = d.filter(pl.col("split") == "development")
        val = d.filter(pl.col("split") == "validation")
        if dev.height == 0 or val.height == 0:
            continue
        known = dev["closed_ts"].to_numpy()
        t = np.sort(val["t"].to_numpy())
        unknown_counts = np.array([(known >= x).sum() for x in t])
        out[h] = {"validation_decisions": int(len(t)), "dev_rows": int(dev.height),
                  "share_decisions_with_any_unknown_dev_outcome": float((unknown_counts > 0).mean()),
                  "mean_share_of_dev_rows_unknown": float(unknown_counts.mean() / dev.height)}
    return out


def known_before(pool: pl.DataFrame, cutoff_ts: int, embargo_days: int, *, legacy_v3: bool = False) -> pl.DataFrame:
    """Require recorded outcome availability; closure alone is permitted only for labelled V3 replay."""
    column = "closed_ts" if legacy_v3 else "outcome_known_ts"
    if column not in pool.columns:
        raise ValueError(f"{column} is required for chronological training")
    return pool.filter((pl.col(column) + embargo_days * 86400) < cutoff_ts)


def _fit_predict(name: str, train: pl.DataFrame, test: pl.DataFrame) -> np.ndarray:
    mdl = M.MODELS[name]().fit(train, T.event_weights(train))
    return mdl.predict(test)


def evaluation_fingerprint(cfg, rules: dict) -> dict:
    from . import fingerprint as FP
    d = processed_dir(cfg)
    names = ['observations.parquet', 'markets.parquet', 'outcomes_research.parquet']
    if 'outcome_known_ts' not in pl.read_parquet_schema(d / 'markets.parquet'):
        names.append('outcome_availability.parquet')
    configs = [cfg.path('config', n) for n in ('research.yaml', 'preregistration_v2.yaml', 'preregistration_v3.yaml')]
    return FP.fingerprint(cfg.root, [d / n for n in names], configs, {}, rules)


def evaluate(cfg, embargo_days: int, B: int = 2000, models=("logistic", "isotonic", "hierarchical", "regime"),
             min_train: int = 50, *, legacy_v3: bool = False, frozen_fingerprint: dict | None = None) -> dict:
    if not legacy_v3:
        from . import fingerprint as FP
        if not frozen_fingerprint:
            raise FP.FingerprintMismatch('strict evaluation requires a frozen material-input fingerprint')
        rules = {'embargo_days': embargo_days, 'B': B, 'models': list(models), 'min_train': min_train}
        differences = [x for x in FP.compare(frozen_fingerprint, evaluation_fingerprint(cfg, rules)) if x != 'git:commit']
        if differences:
            raise FP.FingerprintMismatch('frozen inputs changed since freezing: ' + ', '.join(differences))
    obs = load(cfg, legacy_v3=legacy_v3)
    res = {}
    for h in HORIZONS:
        d = obs.filter(pl.col("horizon") == h).sort("t")
        val = d.filter(pl.col("split") == "validation")
        if val.height < 20:
            continue
        pool = d
        t0 = int(val["t"].min())
        edges = np.arange(t0, int(val["t"].max()) + WEEK, WEEK)
        preds = {m: np.full(val.height, np.nan) for m in models}
        used = np.zeros(val.height, bool)
        vt = val["t"].to_numpy()
        for a, b in zip(edges[:-1], edges[1:]):
            blk = (vt >= a) & (vt < b)
            if not blk.any():
                continue
            train = known_before(pool, int(a), embargo_days, legacy_v3=legacy_v3)
            if train.height < min_train:
                continue
            test = val.filter(pl.Series(blk))
            used |= blk
            for m in models:
                preds[m][blk] = _fit_predict(m, train, test)
        keep = used
        if not keep.any():
            continue
        v = val.filter(pl.Series(keep))
        wv, yv = T.event_weights(v), v["y"].to_numpy()
        base = M.Identity().predict(v)
        for m in models:
            ph = preds[m][keep]
            entry = {"n_obs": int(v.height), "embargo_days": embargo_days}
            for metric, fn in (("brier", brier), ("logloss", log_loss_terms)):
                r = ratio_summary(fn(ph, yv) - fn(base, yv), wv, v["event_id"].to_numpy(), B, 6)
                entry[metric] = {k: r[k] for k in ("est", "lo", "hi", "p", "n_clusters")}
            res[f"{h}|{m}"] = entry
    return res


def run(cfg, B: int = 2000) -> dict:
    t0 = time.time()
    obs = load(cfg, legacy_v3=True)
    out = {"kind": "v3_purged_walk_forward", "created": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "is_independent_validation": False,
           "note": ("Legacy V3 reproduction uses market closure as the assumed availability time. "
                    "Validation was seen in V2 and is not independent evidence."),
           "leakage_audit_v2_design": leakage_audit(obs), "by_embargo_days": {}}
    for e in EMBARGO_DAYS:
        out["by_embargo_days"][str(e)] = evaluate(cfg, e, B, legacy_v3=True)
    out["runtime_seconds"] = round(time.time() - t0, 1)
    from ..validation.runner import clean
    p = cfg.path("experiments", "results") / "v3_walkforward.json"
    p.write_text(json.dumps(clean(out), indent=1))
    with (cfg.path("experiments", "results") / "registry.jsonl").open("a") as f:
        f.write(json.dumps({"campaign": "V3", "kind": "purged_walk_forward_c5", "created": out["created"],
                            "is_independent_validation": False, "n_experiments": sum(len(v) for v in out["by_embargo_days"].values())}) + "\n")
    return out
