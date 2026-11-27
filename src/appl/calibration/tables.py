"""Calibration cells: one (horizon, probability region, side) at a time.

Accuracy and economics are reported separately. A calibration difference is NOT an edge until it exceeds
costs. Costs are a HYPOTHETICAL SENSITIVITY (dataset A has no spreads or quotes)."""
from __future__ import annotations

import numpy as np
import polars as pl

from ..statistics.core import brier, log_loss_terms
from .stats import ratio_summary

LEVELS = [0.05, 0.10, 0.20, 0.30, 0.40, 0.50, 0.60, 0.70, 0.80, 0.85, 0.90, 0.95, 0.97, 0.98, 0.99]
EDGES = [0.0, 0.075, 0.15, 0.25, 0.35, 0.45, 0.55, 0.65, 0.75, 0.825, 0.875, 0.925, 0.96, 0.975, 0.985, 1.0]
COARSE = {"longshot": (0.0, 0.15), "middle": (0.15, 0.85), "favorite": (0.85, 0.95), "heavy_favorite": (0.95, 1.0)}


def region_mask(q: np.ndarray, lo: float, hi: float) -> np.ndarray:
    return (q >= lo) & ((q < hi) | ((hi >= 1.0) & (q <= 1.0)))


def contract_view(df: pl.DataFrame, side: str) -> pl.DataFrame:
    """Side A: the first-listed outcome at price p with outcome y. Side B: its complement at 1-p with 1-y."""
    if side == "A":
        return df.with_columns(pl.col("p").alias("q"), pl.col("y").alias("z"))
    return df.with_columns((1 - pl.col("p")).alias("q"), (1 - pl.col("y")).alias("z"))


def event_weights(df: pl.DataFrame) -> np.ndarray:
    """w = 1 / (number of eligible markets of the same event at the same horizon). Fixed by the sampling
    design and by t, never by later price or outcome."""
    n = df.group_by(["horizon", "event_id"]).len().rename({"len": "_n"})
    return (1.0 / df.join(n, on=["horizon", "event_id"], how="left")["_n"]).to_numpy()


def unit_cost(q: np.ndarray, cat: np.ndarray, fee_rates: dict, half_spread: float, fee_mult: float) -> np.ndarray:
    rate = np.array([fee_rates.get(c, fee_rates["other"]) for c in cat.tolist()])
    return half_spread + fee_mult * rate * q * (1 - q)


def conservative_binary(q, z, w, cl, boot: dict) -> dict:
    """Widen a bootstrap result for a binary outcome when it is too optimistic.

    The cluster bootstrap and the robust normal p-value collapse when nearly every outcome in a cell is the
    same (9 wins out of 9 gives a hairline interval around a positive difference). The honest uncertainty
    about a frequency near 0 or 1 is that of a binomial with the EFFECTIVE number of independent events.
    Effective n = (sum of cluster weights)^2 / sum of squared cluster weights. The Wilson score interval and an
    exact binomial test use it; the reported interval is the UNION of the bootstrap and Wilson intervals and
    the reported p-value is the LARGER of the robust and the exact p-values."""
    from scipy import stats as sps
    uniq, inv = np.unique(cl, return_inverse=True)
    Wc = np.bincount(inv, weights=w)
    n_eff = float(Wc.sum() ** 2 / np.sum(Wc ** 2))
    if not np.isfinite(boot["est"]) or n_eff < 1:
        return boot
    mq = float((w * q).sum() / w.sum())
    f = float((w * z).sum() / w.sum())
    k = f * n_eff
    zc = 1.959964
    den = 1 + zc ** 2 / n_eff
    ctr = (f + zc ** 2 / (2 * n_eff)) / den
    half = zc * np.sqrt(f * (1 - f) / n_eff + zc ** 2 / (4 * n_eff ** 2)) / den
    w_lo, w_hi = ctr - half - mq, ctr + half - mq
    p_exact = float(sps.binomtest(int(round(k)), int(round(n_eff)), min(max(mq, 1e-9), 1 - 1e-9)).pvalue) if n_eff >= 1 else 1.0
    out = dict(boot)
    out["lo"], out["hi"] = min(boot["lo"], w_lo), max(boot["hi"], w_hi)
    out["p"] = max(boot["p"], p_exact) if np.isfinite(boot["p"]) else p_exact
    out["n_eff_events"], out["wilson_lo"], out["wilson_hi"], out["p_exact"] = n_eff, w_lo, w_hi, p_exact
    return out


def cell_stats(v: pl.DataFrame, w: np.ndarray, costs: dict, B: int = 2000, seed: int = 0) -> dict:
    """v has columns q, z, event_id, category, month. Returns accuracy and economics, separately."""
    q, z = v["q"].to_numpy(), v["z"].to_numpy()
    cl = v["event_id"].to_numpy()
    diff = ratio_summary(z - q, w, cl, B, seed)
    if len(q) >= 2:
        diff = conservative_binary(q, z, w, cl, diff)
    out = {"n_obs": int(len(q)), **{f"diff_{k}": diff[k] for k in ("n_clusters", "est", "lo", "hi", "se", "p")}}
    for k in ("n_eff_events", "wilson_lo", "wilson_hi", "p_exact"):
        if k in diff:
            out[k] = diff[k]
    if len(q) == 0:
        return out
    W = w.sum()
    out["mean_q"] = float((w * q).sum() / W)
    out["freq"] = float((w * z).sum() / W)
    out["brier"] = float((w * brier(q, z)).sum() / W)
    out["logloss"] = float((w * log_loss_terms(q, z)).sum() / W)
    # stability across calendar months of the scheduled end
    months, same, tot = v["month"].to_numpy(), 0, 0
    sign = np.sign(diff["est"]) if np.isfinite(diff["est"]) else 0
    for mth in np.unique(months):
        m = months == mth
        if len(np.unique(cl[m])) >= 5:
            tot += 1
            same += np.sign(((z[m] - q[m]) * w[m]).sum()) == sign
    out["months_with_5_clusters"], out["months_same_sign"] = int(tot), int(same)
    # economics: buy the contract itself, or buy its complement (the only way to bet on overpricing)
    cat = v["category"].to_numpy()
    c_base = unit_cost(q, cat, costs["fee_rate_by_category"], costs["base_half_spread"], 1.0)
    cbar = float((w * c_base).sum() / w.sum())
    for name, sgn in (("net_buy", 1.0), ("net_complement", -1.0)):
        s = ratio_summary(sgn * (z - q) - c_base, w, cl, B, seed)
        # interval widened consistently with the (conservative) difference interval
        lo_c = (out["diff_lo"] if sgn > 0 else -out["diff_hi"]) - cbar
        hi_c = (out["diff_hi"] if sgn > 0 else -out["diff_lo"]) - cbar
        out[name] = {"est": s["est"], "lo": min(s["lo"], lo_c), "hi": max(s["hi"], hi_c), "p": s["p"]}
    grid = {}
    for hs in costs["half_spread_grid"]:
        for fm in costs["fee_multiplier_grid"]:
            c = unit_cost(q, cat, costs["fee_rate_by_category"], hs, fm)
            grid[f"hs{hs}_fee{fm}"] = {"net_buy": float((w * ((z - q) - c)).sum() / W),
                                       "net_complement": float((w * (-(z - q) - c)).sum() / W)}
    out["cost_grid"] = grid
    out["executable_quotes_observed"] = False
    return out


def region_table(df: pl.DataFrame, horizon: str, side: str, lo: float, hi: float, costs: dict,
                 B: int = 2000, seed: int = 0) -> dict:
    d = df.filter(pl.col("horizon") == horizon)
    w_all = event_weights(d)
    v = contract_view(d, side).with_columns(pl.Series("_w", w_all))
    m = region_mask(v["q"].to_numpy(), lo, hi)
    sub = v.filter(pl.Series(m))
    return cell_stats(sub, sub["_w"].to_numpy(), costs, B, seed)
