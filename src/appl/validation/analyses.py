"""Campaign-level analyses: the 2x2 primary test, calibration, overfitting diagnostics."""
from __future__ import annotations

import numpy as np

from ..statistics import core as st
from ..strategies.registry import Columns, Variant, apply_variant
from .evaluate import Context, per_signal


def two_by_two(ctx: Context, ex: dict, F: Columns, prereg: dict, cooldown: int, mid_range, B: int, seed: int) -> dict:
    """Large/normal x stable/volatile, identical filters and cooldown in every cell."""
    h = prereg["primary_hypothesis"]
    w = h["stable"]["vol_window_s"]
    large_th = h["large"]["threshold"]
    act = h["activity"]

    def cell(size: str, regime: str):
        def rule(F, size=size, regime=regime):
            m = (F["size_pct"] >= large_th) if size == "large" else (F["size_rel_median"] <= 1.0)
            pct = F[f"rvpct_{w}"]
            m = m & (pct <= h["stable"]["vol_percentile_max"] if regime == "stable"
                     else pct >= h["volatile"]["vol_percentile_min"])
            m = m & (F[f"nord_{w}"] >= act["min_orders_in_window"]) & (F["spread_pre"] <= act["max_spread"] + 1e-9)
            return m, F["side"].astype(np.int8)

        return Variant("S03", f"cell-{size}-{regime}", "2x2 cell", rule)

    recs = {}
    for size in ("large", "normal"):
        for regime in ("stable", "volatile"):
            rows, d = apply_variant(cell(size, regime), F, mid_range, cooldown)
            recs[(size, regime)] = per_signal(ctx, ex, rows, d)
    out = {}
    for split in ("development", "validation"):
        per_cell = {}
        for key, rec in recs.items():
            m = rec["split"] == split
            per_cell[key] = {metric: st.cluster_sums(rec[metric][m], rec["cluster"][m], rec["weight"][m])
                             for metric in ("gross", "net", "drift_300")}
        res = {"cells": {}}
        for metric in ("gross", "net", "drift_300"):
            clusters = sorted(set().union(*[set(per_cell[k][metric][0].tolist()) for k in per_cell]))
            pos = {c: i for i, c in enumerate(clusters)}
            S = np.zeros((4, len(clusters)))
            W = np.zeros_like(S)
            keys = list(per_cell)
            for i, k in enumerate(keys):
                u, s, wgt = per_cell[k][metric]
                for c, a, b in zip(u.tolist(), s, wgt):
                    S[i, pos[c]], W[i, pos[c]] = a, b

            def contrast(idx):
                num, den = S[:, idx].sum(axis=-1), W[:, idx].sum(axis=-1)
                with np.errstate(invalid="ignore", divide="ignore"):
                    return num / den

            full = contrast(np.arange(len(clusters)))
            rng = np.random.default_rng(seed)
            draws = np.array([contrast(rng.integers(0, len(clusters), len(clusters))) for _ in range(B)]) \
                if len(clusters) > 1 else np.empty((0, 4))
            order = {k: i for i, k in enumerate(keys)}
            ls, lv, ns, nv = (order[("large", "stable")], order[("large", "volatile")],
                              order[("normal", "stable")], order[("normal", "volatile")])
            for k, i in order.items():
                name = f"{k[0]}-{k[1]}"
                cell_out = res["cells"].setdefault(name, {})
                col = draws[:, i][~np.isnan(draws[:, i])] if len(draws) else np.array([])
                cell_out[metric] = {
                    "mean": None if full[i] != full[i] else float(full[i]),
                    "ci": [float(np.quantile(col, .025)), float(np.quantile(col, .975))] if col.size else [None, None],
                    "clusters": int((W[i] > 0).sum())}
            for label, fn in (("interaction", lambda a: (a[..., ls] - a[..., ns]) - (a[..., lv] - a[..., nv])),
                              ("large_stable_minus_large_volatile", lambda a: a[..., ls] - a[..., lv]),
                              ("large_stable_minus_normal_stable", lambda a: a[..., ls] - a[..., ns])):
                point = fn(full)
                dist = fn(draws) if len(draws) else np.array([])
                dist = dist[~np.isnan(dist)]
                res.setdefault(label, {})[metric] = {
                    "mean": None if point != point else float(point),
                    "ci": [float(np.quantile(dist, .025)), float(np.quantile(dist, .975))] if dist.size else [None, None]}
        out[split] = res
    return out


def calibration_study(ctx: Context, grid_rows: np.ndarray) -> dict:
    """Is the unmodified market probability calibrated? Plus the category base-rate baseline."""
    y, mid, cl, cat, split = (a[grid_rows] for a in (ctx.y, ctx.mid_pre, ctx.cluster, ctx.category, ctx.split))
    w = st.causal_weights(cl)
    out = {"by_split": {}}
    dev = (split == "development") & ~np.isnan(y)
    base = {c: float(np.average(y[dev & (cat == c)], weights=w[dev & (cat == c)])) for c in np.unique(cat[dev])}
    overall = float(np.average(y[dev], weights=w[dev])) if dev.any() else 0.5
    for s in ("development", "validation"):
        m = (split == s) & ~np.isnan(y)
        res = {}
        for c in ["ALL"] + sorted(np.unique(cat[m]).tolist()):
            mm = m if c == "ALL" else m & (cat == c)
            if not mm.any():
                continue
            br = np.array([base.get(k, overall) for k in cat[mm]])
            table = st.reliability(mid[mm], y[mm], w[mm])
            res[c] = {"n": int(mm.sum()), "clusters": int(len(np.unique(cl[mm]))),
                      "brier_market": float(np.average(st.brier(mid[mm], y[mm]), weights=w[mm])),
                      "brier_category_base_rate": float(np.average(st.brier(br, y[mm]), weights=w[mm])),
                      "logloss_market": float(np.average(st.log_loss_terms(mid[mm], y[mm]), weights=w[mm])),
                      "accuracy_market": float(np.average((mid[mm] > 0.5) == (y[mm] == 1), weights=w[mm])),
                      "ece_market": st.ece(table), "reliability": table}
        out["by_split"][s] = res
    out["category_base_rates_from_development"] = base
    return out


def overfitting_diagnostics(contribs: dict[str, tuple], cluster_order: list[str], min_clusters: int) -> dict:
    """DSR for the best development strategy and PBO over the whole grid.
    `contribs[id]` = (clusters, S, W) of development net P&L."""
    names = [k for k, v in contribs.items() if len(v[0]) >= 2]
    if len(names) < 2 or len(cluster_order) < 20:
        return {"deflated_sharpe": {"dsr": None, "reason": "not enough data"}, "pbo": {"pbo": None}}
    pos = {c: i for i, c in enumerate(cluster_order)}
    M = np.zeros((len(cluster_order), len(names)))
    sharpes = np.full(len(names), np.nan)
    series = {}
    for j, name in enumerate(names):
        u, s, w = contribs[name]
        r = s / w.mean()  # cluster contribution scaled by the strategy's typical cluster weight
        for c, v in zip(u.tolist(), r):
            if c in pos:
                M[pos[c], j] = v
        series[name] = r
        sharpes[j] = st.sharpe(r)
    eligible = [j for j, n in enumerate(names) if len(contribs[n][0]) >= min_clusters and sharpes[j] == sharpes[j]]
    result = {"pbo": st.pbo_cscv(M)}
    if eligible:
        best = max(eligible, key=lambda j: sharpes[j])
        # The luck benchmark uses the spread of ELIGIBLE trials only. A trial seen in 2-4 clusters can
        # have a near-zero variance and an absurd Sharpe, which made the benchmark meaningless.
        d = st.deflated_sharpe(series[names[best]], sharpes[eligible])
        d["strategy"] = names[best]
        result["deflated_sharpe"] = {k: (None if isinstance(v, float) and v != v else v) for k, v in d.items()}
    else:
        result["deflated_sharpe"] = {"dsr": None, "reason": "no strategy with enough clusters"}
    p = result["pbo"].get("pbo")
    if isinstance(p, float) and p != p:
        result["pbo"]["pbo"] = None
    return result
