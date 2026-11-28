"""V3 pipeline: purged walk-forward entry decisions, settlement economics, management on selected positions only,
portfolio accounting. Evidence level L2 throughout (no historical order book). Outcomes are read ONLY through
validation/cal_outcomes (the single tested reader) and are joined AFTER decisions are made."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..calibration.observations import HORIZONS
from ..calibration.stats import ratio_summary
from ..entry_models import decide as D
from ..entry_models import pricing
from ..entry_models.em1 import Bundle
from ..position_management import policies as PM
from ..priceset.build import processed_dir
from ..validation.cal_outcomes import join_outcomes

WEEK = 7 * 86400
MGMT = ("M01", "M02", "M03", "M04", "M05", "M07", "M08")


def evaluation_fingerprint(cfg, rules: dict) -> dict:
    """Freeze every file read by the strict walk-forward path and its runtime parameters."""
    from . import fingerprint as FP
    d = processed_dir(cfg)
    names = ["observations.parquet", "markets.parquet", "outcomes_research.parquet",
             "series_daily.parquet", "series_hourly.parquet", "series_five.parquet"]
    if "outcome_known_ts" not in pl.read_parquet_schema(d / "markets.parquet"):
        names.append("outcome_availability.parquet")
    configs = [cfg.path("config", n) for n in ("research.yaml", "execution.yaml", "preregistration_v2.yaml", "preregistration_v3.yaml")]
    return FP.fingerprint(cfg.root, [d / n for n in names], configs, {}, rules)


def load_pool(cfg, *, legacy_v3: bool = False) -> pl.DataFrame:
    """V2 observations (calibration subset) with outcomes and market close time. Training use only."""
    from .walkforward import load
    return load(cfg, legacy_v3=legacy_v3)


def train_bundle(pool: pl.DataFrame, cutoff_ts: int, embargo_days: int, regime: bool = False, *, legacy_v3: bool = False, min_train: int = 60) -> Bundle:
    from .walkforward import known_before
    known = known_before(pool, cutoff_ts, embargo_days, legacy_v3=legacy_v3)
    return Bundle(regime).fit(known, T.event_weights, min_rows=min_train)


def updates_for(row: dict, bundle: Bundle, obs_by_cid: dict) -> list[dict]:
    """Later-horizon reassessments of one position with the entry-time frozen parameters: p_hat of the HELD side."""
    out = []
    for o in obs_by_cid.get(row["market_id"], []):
        if o["t"] <= row["entry_grid_ts"] or o["horizon"] == row["horizon"] or o["horizon"] not in bundle.models:
            continue
        m = bundle.models[o["horizon"]]
        sub = pl.DataFrame([o])
        if not m.in_range(sub)[0]:
            continue
        ph, se = m.predict(sub)
        out.append({"t": o["t"], "p_hat_side": float(ph[0] if row["side"] == "A" else 1.0 - ph[0]), "se": float(se[0])})
    return sorted(out, key=lambda u: u["t"])


def walk_forward(cfg, costs: dict, bands: list, latency_s: float, k: float = 1.0, fee_mult: float = 1.0,
                 spread_mult: float = 1.0, embargo_days: int = 2, regime: bool = False, min_train: int = 150,
                 progress=None, *, legacy_v3: bool = False, frozen_fingerprint: dict | None = None) -> pl.DataFrame:
    """Decisions for every V2 development and validation observation, each made with a model trained only on rows
    whose outcome was known before the decision block began (weekly blocks, expanding window)."""
    if not legacy_v3:
        from . import fingerprint as FP
        rules = {"costs": costs, "bands": bands, "latency_s": latency_s, "k": k, "fee_mult": fee_mult,
                 "spread_mult": spread_mult, "embargo_days": embargo_days, "regime": regime, "min_train": min_train,
                 "max_wait_s": cfg.execution.base.max_wait_seconds}
        if not frozen_fingerprint:
            raise FP.FingerprintMismatch("strict evaluation requires a frozen material-input fingerprint")
        expected = evaluation_fingerprint(cfg, rules)
        differences = FP.compare(frozen_fingerprint, expected)
        differences = [x for x in differences if x != "git:commit"]
        if differences:
            raise FP.FingerprintMismatch("frozen inputs changed since freezing: " + ", ".join(differences))
    pool = load_pool(cfg, legacy_v3=legacy_v3)
    store = D.SeriesStore(cfg)
    obs_cols = [c for c in pool.columns if c not in ("y", "y_first", "status", "closed_ts", "outcome_known_ts")]
    close_times = dict(zip(pool["cid"].to_list(), pool["closed_ts"].to_list()))
    obs_by_cid: dict = {}
    for r in pool.select(obs_cols).iter_rows(named=True):
        obs_by_cid.setdefault(r["cid"], []).append(r)
    obs_by_cid = {c: v for c, v in obs_by_cid.items()}
    ts = pool["t"].to_numpy()
    edges = np.arange(int(ts.min()), int(ts.max()) + WEEK, WEEK)
    parts = []
    for a, b in zip(edges[:-1], edges[1:]):
        blk = pool.filter((pl.col("t") >= a) & (pl.col("t") < b))
        if blk.height == 0:
            continue
        bundle = train_bundle(pool, int(a), embargo_days, regime, legacy_v3=legacy_v3, min_train=60 if legacy_v3 else min_train)
        # rows have market_id in the journal; updates need market_id naming
        bundle_obs = blk.select(obs_cols)
        # only horizons with a fitted model get decisions; the rest are journaled as rejected (no model)
        from ..v31.execution_checks import ExecRules
        J = D.decide(bundle_obs, bundle, store, costs, latency_s, k, fee_mult, spread_mult, bands,
                     exec_rules=None if legacy_v3 else ExecRules(max_wait_s=cfg.execution.base.max_wait_seconds),
                     closed_ts=close_times, legacy_v3=legacy_v3)
        if J.height:
            ups = []
            for r in J.iter_rows(named=True):
                ups.append(updates_for(r, bundle, obs_by_cid) if r["accepted"] else [])
            J = J.with_columns(pl.Series("n_updates", [len(u) for u in ups]),
                               pl.Series("_updates_json", [json.dumps(u) for u in ups]))
            parts.append(J)
        if progress:
            progress(f"block {a}: {blk.height} obs, {sum(len(m.cats) > 0 for m in bundle.models.values())} horizon models")
    return pl.concat(parts, how="diagonal_relaxed")


def attach_outcomes(cfg, J: pl.DataFrame) -> pl.DataFrame:
    """Join the settled outcome (and close time) of each market. Decisions were made before this call."""
    from ..validation.cal_outcomes import load as load_o
    o = load_o(cfg).select("cid", "y_first", "status").rename({"cid": "market_id"})
    mk = pl.read_parquet(processed_dir(cfg) / "markets.parquet").select("cid", "closed_ts").rename({"cid": "market_id"})
    return J.join(o, on="market_id", how="left").join(mk, on="market_id", how="left").with_columns(
        pl.col("y_first").cast(pl.Float64).alias("y"))


def economics(J: pl.DataFrame) -> pl.DataFrame:
    """Per accepted position: payoff of the held side, gross, costs, net, per dollar. Needs y (settled)."""
    a = J.filter(pl.col("accepted") & pl.col("y").is_not_null())
    z = np.where(a["side"].to_numpy() == "A", a["y"].to_numpy(), 1.0 - a["y"].to_numpy())
    ask = a["assumed_ask"].to_numpy()
    hs = a["half_spread_assumed"].to_numpy()
    fee = a["fee_rate"].to_numpy() * a["fee_mult"].to_numpy() * ask * (1 - ask)
    if "entry_reference_price" in a.columns:   # V3.1: spread actually paid after clipping to valid prices
        ref = a["entry_reference_price"].to_numpy()
        gross = z - ref
        hs = ask - ref                          # spread_cost is what was paid, not the nominal half-spread
    else:                                       # journals written before V3.1 (kept for reproduction of V3 results)
        gross = z - (ask - hs)                  # payoff minus the price before the assumed spread (wrong if the ask was clipped)
    net = z - ask - fee
    return a.with_columns(pl.Series("z", z), pl.Series("gross_pnl_per_share", gross), pl.Series("spread_cost", hs),
                          pl.Series("fee_cost", fee), pl.Series("net_pnl_per_share", net),
                          pl.Series("cost_per_share", ask + fee), pl.Series("net_per_dollar", net / (ask + fee)))


def _event_w(df: pl.DataFrame) -> np.ndarray:
    """1 / (positions of the same event), aligned with the rows of df (a window expression keeps row order)."""
    return df.select((1.0 / pl.len().over("event_id")).alias("w"))["w"].to_numpy()


def event_summary(e: pl.DataFrame, col: str = "net_per_dollar", B: int = 2000, seed: int = 0) -> dict:
    if e.height == 0:
        return {"n_positions": 0, "n_events": 0}
    ev = e["event_id"].to_numpy()
    w = _event_w(e)
    r = ratio_summary(e[col].to_numpy(), w, ev, B, seed)
    pnl = e["net_pnl_per_share"].to_numpy()
    by_ev = e.group_by("event_id").agg(pl.col("net_pnl_per_share").sum().alias("s")).sort("s", descending=True)
    top5 = float(by_ev["s"].head(5).sum())
    tot = float(by_ev["s"].sum())
    e_wo = e.filter(~pl.col("event_id").is_in(by_ev["event_id"].head(5).implode()))
    wo = None
    if e_wo.height:
        w2 = _event_w(e_wo)
        rr = ratio_summary(e_wo[col].to_numpy(), w2, e_wo["event_id"].to_numpy(), B, seed)
        wo = {k: rr[k] for k in ("est", "lo", "hi")}
    return {"n_positions": e.height, "n_events": int(r["n_clusters"]), "win_rate": float((e["z"] > 0.5).mean()),
            "mean_gross_per_share": float(e["gross_pnl_per_share"].mean()), "mean_spread_cost": float(e["spread_cost"].mean()),
            "mean_fee_cost": float(e["fee_cost"].mean()), "mean_net_per_share": float(pnl.mean()),
            "net_per_dollar": {k: r[k] for k in ("est", "lo", "hi", "p")}, "top5_event_profit_share": (top5 / tot) if tot > 0 else None,
            "net_per_dollar_without_top5_events": wo, "mean_entry_price": float(e["assumed_ask"].mean()),
            "entry_price_quantiles": {q: float(np.quantile(e["assumed_ask"].to_numpy(), q)) for q in (0.1, 0.5, 0.9)},
            "holding_days_quantiles": _holding(e)}


def _holding(e: pl.DataFrame) -> dict | None:
    if "closed_ts" not in e.columns:
        return None
    d = ((e["closed_ts"] - e["entry_grid_ts"]).cast(pl.Float64) / 86400.0).drop_nulls().to_numpy()
    return {q: float(np.quantile(d, q)) for q in (0.1, 0.5, 0.9)} if len(d) else None


def rejection_table(J: pl.DataFrame) -> dict:
    return {"observed": J.height, "accepted": int(J["accepted"].sum()),
            "rejected_by_reason": {r["reason"]: r["len"] for r in J.filter(~pl.col("accepted")).group_by("reason").len().iter_rows(named=True)}}


def manage(cfg, E_: pl.DataFrame, store: D.SeriesStore, costs: dict, latency_s: float, f=0.5, a=0.25, k=1.0) -> pl.DataFrame:
    """Run every management policy on the IDENTICAL accepted positions. Returns one row per position and policy."""
    rows = []
    for r in E_.iter_rows(named=True):
        series = store.get(r["market_id"])
        t, p = D.merged_path(series, r["scheduled_end"])
        sel = (t > r["entry_grid_ts"]) & (t <= r["scheduled_end"])
        t, p = t[sel], p[sel]
        q = p if r["side"] == "A" else 1.0 - p
        c0 = r["cost_per_share"]
        res = PM.simulate_policies(t.astype(float), q, c0, r["z"], r["half_spread_assumed"], r["fee_rate"], r["fee_mult"], latency_s,
                                   json.loads(r["_updates_json"]), f=f, a=a, k=k)
        for m, v in res.items():
            rows.append({"market_id": r["market_id"], "horizon": r["horizon"], "event_id": r["event_id"], "policy": m, "pnl_per_share": v["pnl"],
                         "cost_per_share": c0, "traded": v["traded"], "failed": v["failed"], "reason": v["reason"],
                         "exit_t": v["exit_t"], "exit_value": v.get("exit_value"), "extra_capital": v.get("extra_capital", 0.0), "broke_even": v.get("broke_even"),
                         "gap": v.get("gap"), "split": r["split"]})
    return pl.DataFrame(rows, infer_schema_length=None)


def management_summary(M: pl.DataFrame, B: int = 1000, seed: int = 0) -> dict:
    out = {}
    hold = M.filter(pl.col("policy") == "M01").select("market_id", "horizon", "event_id", pl.col("pnl_per_share").alias("h"), "cost_per_share")
    for m in MGMT:
        if m == "M01":
            continue
        d = M.filter(pl.col("policy") == m).join(hold.drop("cost_per_share"), on=["market_id", "horizon", "event_id"], validate="1:1")
        if d.height == 0:
            continue
        diff = (d["pnl_per_share"] - d["h"]).to_numpy()
        ev = d["event_id"].to_numpy()
        w = _event_w(d)
        r = ratio_summary(diff, w, ev, B, seed)
        out[m] = {"n_positions": d.height, "traded_share": float(d["traded"].mean()), "failed_exit_share": float(d["failed"].mean()),
                  "mean_pnl_per_share": float(d["pnl_per_share"].mean()), "mean_pnl_hold": float(d["h"].mean()),
                  "improvement_vs_hold_per_share": {k_: r[k_] for k_ in ("est", "lo", "hi", "p")},
                  "mean_extra_capital_per_share": float(d["extra_capital"].mean())}
        if m == "M04":
            tr = d.filter(pl.col("traded"))
            out[m]["scratch_broke_even_share"] = float(tr["broke_even"].cast(pl.Float64).mean()) if tr.height else None
    return out
