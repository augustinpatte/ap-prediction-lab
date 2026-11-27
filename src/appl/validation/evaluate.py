"""Score a set of signals against outcomes. This is the only place outcomes meet signals.

Accounting layers (per share, in probability units):
  gross          payoff - token mid at the decision observation      (theoretical, untradeable)
  after_fee_mid  gross - fee at mid
  after_exec     payoff - simulated fill price                       (book walk, no fee)
  net            after_exec - taker fee
Platform rewards are excluded everywhere. Operating costs are applied at portfolio level.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import polars as pl

from ..execution_simulation.fees import fee_per_share
from ..execution_simulation.fills import HORIZONS_S, LIMIT, OK, REASONS
from ..statistics import core as st
from ..statistics.matching import ControlPool, strata_keys


@dataclass
class Context:
    """Arrays aligned on the feature `row` index, restricted to research splits."""
    cluster: np.ndarray
    category: np.ndarray
    split: np.ndarray
    market: np.ndarray
    y: np.ndarray            # NaN where unknown (final split, non-binary, unresolved)
    resolved: np.ndarray
    fee_rate: np.ndarray
    secs_close: np.ndarray
    spread: np.ndarray
    rel_median: np.ndarray
    mid_pre: np.ndarray
    side: np.ndarray
    t: np.ndarray


def make_context(features: pl.DataFrame, splits: pl.DataFrame, outcomes: pl.DataFrame,
                 fee_rates: dict, allowed_splits=("development", "validation")) -> Context:
    j = (features.select("row", "market_id", "cluster_id", "category", "t_ms", "side", "mid_pre",
                         "spread_pre", "size_rel_median", "secs_to_sched_close")
         .join(splits.select("market_id", "split"), on="market_id", how="left")
         .join(outcomes.select("market_id", "y", "resolved_ms"), on="market_id", how="left")
         .sort("row"))
    if j.height != features.height:
        raise ValueError("duplicate rows after join: outcomes or splits are not unique per market")
    y = j["y"].cast(pl.Float64).to_numpy().copy()
    split = j["split"].to_numpy()
    y[~np.isin(split, list(allowed_splits))] = np.nan
    f = lambda c: j[c].cast(pl.Float64).to_numpy()  # noqa: E731
    cat = j["category"].to_numpy()
    rate = np.array([fee_rates.get(c, fee_rates["other"]) for c in cat])
    return Context(j["cluster_id"].to_numpy(), cat, split, j["market_id"].to_numpy(), y,
                   f("resolved_ms"), rate, f("secs_to_sched_close"), f("spread_pre"),
                   f("size_rel_median"), f("mid_pre"), f("side"), j["t_ms"].to_numpy())


def per_signal(ctx: Context, ex: dict, rows: np.ndarray, d: np.ndarray, fee_multiplier: float = 1.0,
               model_limit: np.ndarray | None = None) -> dict:
    """One record per signal. `model_limit` (token price) additionally rejects expensive fills."""
    yes = d == 1
    y = ctx.y[rows]
    mid = ex["exec_mid"][rows]
    exec_t = ex["exec_t"][rows]
    live = ~np.isnan(y) & ~np.isnan(exec_t) & (exec_t < ctx.resolved[rows])
    token_mid = np.where(yes, mid, 1 - mid)
    payoff = np.where(yes, y, 1 - y)
    gross = np.where(live, payoff - token_mid, np.nan)
    rate = ctx.fee_rate[rows]
    after_fee_mid = gross - fee_per_share(token_mid, rate, fee_multiplier)
    status = np.where(yes, ex["status_yes"][rows], ex["status_no"][rows]).copy()
    fill = np.where(yes, ex["fill_yes"][rows], ex["fill_no"][rows])
    if model_limit is not None:
        status[(status == OK) & ~(fill <= model_limit + 1e-9)] = LIMIT
    filled = live & (status == OK)
    after_exec = np.where(filled, payoff - fill, np.nan)
    net = after_exec - np.where(filled, fee_per_share(np.nan_to_num(fill), rate, fee_multiplier), 0.0)
    rec = {"weight": st.causal_weights(ctx.cluster[rows]), "rows": rows, "d": d, "cluster": ctx.cluster[rows], "category": ctx.category[rows],
           "split": ctx.split[rows], "market": ctx.market[rows], "t": ctx.t[rows], "y": y, "mid": mid,
           "token_mid": token_mid, "payoff": payoff, "gross": gross, "after_fee_mid": after_fee_mid,
           "after_exec": after_exec, "net": net, "status": status, "filled": filled, "live": live,
           "fill": fill, "secs_close": ctx.secs_close[rows], "spread": ctx.spread[rows]}
    for h in HORIZONS_S:
        mh, th = ex[f"mid_h{h}"][rows], ex[f"t_h{h}"][rows]
        ok = live & (th < ctx.resolved[rows])
        rec[f"drift_{h}"] = np.where(ok, d * (mh - mid), np.nan)
    # random direction at the same moments: exact expectation of a coin-flip side
    nets = []
    for direction, suffix in ((1, "yes"), (-1, "no")):
        st_ = ex[f"status_{suffix}"][rows]
        fl = ex[f"fill_{suffix}"][rows]
        pay = y if direction == 1 else 1 - y
        nets.append(np.where(live & (st_ == OK), pay - fl - fee_per_share(np.nan_to_num(fl), rate, fee_multiplier), np.nan))
    both = np.vstack(nets)
    count = (~np.isnan(both)).sum(axis=0)
    rec["random_net"] = np.where(count > 0, np.nansum(both, axis=0) / np.maximum(count, 1), np.nan)
    return rec


def subset(rec: dict, mask: np.ndarray) -> dict:
    return {k: v[mask] for k, v in rec.items()}


def build_control_pool(ctx: Context, ex: dict, split: str, mid_range=(0.05, 0.95)) -> ControlPool:
    """All normal-sized orders (at or below the trailing median) of one split."""
    rows = np.flatnonzero((ctx.split == split) & (ctx.rel_median <= 1.0)
                          & (ctx.mid_pre >= mid_range[0]) & (ctx.mid_pre <= mid_range[1]))
    rec = per_signal(ctx, ex, rows, ctx.side[rows].astype(np.int8))
    keys = strata_keys(rec["category"], rec["token_mid"], rec["secs_close"], rec["spread"])
    return ControlPool(keys, rec["cluster"], rec["gross"], rec["weight"])


def _stat(values, clusters, weights, B, P, seed, alternative="two-sided") -> dict:
    _, s, w = st.cluster_sums(values, clusters, weights)
    if s.size == 0:
        return {"mean": None, "ci": [None, None], "p": None, "clusters": 0, "mde80": None}
    lo, hi = st.ratio_bootstrap_ci(s, w, B, seed)
    p = st.sign_flip_pvalue(s, P, seed + 1, alternative)
    f = lambda x: None if x != x else float(x)  # noqa: E731
    return {"mean": float(s.sum() / w.sum()), "ci": [f(lo), f(hi)], "p": f(p), "clusters": int(s.size),
            "mde80": f(st.ratio_mde(s, w))}


def _wm(values, clusters, weights):
    m = st.weighted_mean(values, clusters, weights)
    return None if m != m else m


def score(rec: dict, pool: ControlPool | None, B: int = 2000, P: int = 4000, seed: int = 0,
          shift_beta: float | None = None, breakdowns: bool = False) -> dict:
    n = len(rec["rows"])
    live, filled = rec["live"], rec["filled"]
    cl, wt = rec["cluster"], rec["weight"]
    out = {"n_signals": int(n), "n_scored": int(live.sum()), "n_filled": int(filled.sum()),
           "fill_rate": float(filled.sum() / live.sum()) if live.sum() else None}
    reasons = rec["status"][live & ~filled]
    out["rejects"] = {REASONS[int(k)]: int(v) for k, v in zip(*np.unique(reasons, return_counts=True))}
    out["gross"] = _stat(rec["gross"], cl, wt, B, P, seed)
    out["net"] = _stat(rec["net"], cl, wt, B, P, seed + 10, "greater")
    for key in ("after_fee_mid", "after_exec", "random_net"):
        out[key] = _wm(rec[key], cl, wt)
    if pool is not None:
        keys = strata_keys(rec["category"], rec["token_mid"], rec["secs_close"], rec["spread"])
        diff = rec["gross"] - pool.expected(keys, cl)
        out["vs_matched_control"] = _stat(diff, cl, wt, B, P, seed + 20)
    out["subsequent_move"] = {str(h): _stat(rec[f"drift_{h}"], cl, wt, B, P, seed + 30 + i)
                              for i, h in enumerate(HORIZONS_S)}
    for label, vals in (("hit_rate", rec["payoff"]), ("implied_rate", rec["token_mid"])):
        out[label] = _wm(np.where(live & ~np.isnan(rec["mid"]), vals, np.nan), cl, wt)
    usable = live & ~np.isnan(rec["mid"])
    if shift_beta is not None and usable.sum() > 1:
        p_mkt, y, d = rec["mid"][usable], rec["y"][usable], rec["d"][usable]
        p_mod = st.sigmoid(st.logit(p_mkt) + shift_beta * d)
        w = wt[usable]
        out["probability"] = {
            "beta": shift_beta,
            "brier_market": float(np.average(st.brier(p_mkt, y), weights=w)),
            "brier_signal": float(np.average(st.brier(p_mod, y), weights=w)),
            "brier_improvement": _stat(st.brier(p_mkt, y) - st.brier(p_mod, y), cl[usable], wt[usable], B, P, seed + 40),
            "logloss_market": float(np.average(st.log_loss_terms(p_mkt, y), weights=w)),
            "logloss_signal": float(np.average(st.log_loss_terms(p_mod, y), weights=w)),
            "ece_market": st.ece(st.reliability(p_mkt, y, w)),
            "ece_signal": st.ece(st.reliability(p_mod, y, w)),
        }
    _, s_net, w_net = st.cluster_sums(rec["net"], cl, wt)
    if s_net.size > 5:
        order = np.argsort(s_net)  # drop the clusters contributing the most profit
        for k, name in ((1, "net_without_top1_cluster"), (5, "net_without_top5_clusters")):
            keep = order[:-k]
            out[name] = float(s_net[keep].sum() / w_net[keep].sum())
    vals = rec["net"][filled]
    out["median_net_per_share"] = float(np.median(vals)) if vals.size else None
    out["win_rate_filled"] = float((rec["payoff"][filled] == 1).mean()) if vals.size else None
    if breakdowns:
        token = rec["token_mid"]
        groups = {
            "by_category": rec["category"],
            "by_token_price": np.where(token < 0.2, "<0.20", np.where(token < 0.4, "0.20-0.40", np.where(
                token < 0.6, "0.40-0.60", np.where(token < 0.8, "0.60-0.80", ">=0.80")))),
            "by_secs_to_sched_close": np.where(rec["secs_close"] < 900, "<15m", np.where(
                rec["secs_close"] < 3600, "15m-1h", np.where(rec["secs_close"] < 21600, "1h-6h", ">6h"))),
        }
        for name, lab in groups.items():
            table = {}
            for g in np.unique(lab[live]) if live.any() else []:
                m = lab == g
                _, a, _wa = st.cluster_sums(rec["gross"][m], cl[m], wt[m])
                table[str(g)] = {"clusters": int(a.size), "gross": _wm(rec["gross"][m], cl[m], wt[m]),
                                 "net": _wm(rec["net"][m], cl[m], wt[m])}
            out[name] = table
    return out
