"""Event-cluster inference for weighted ratio estimators: sum(w * x) / sum(w), clusters are whole events.

p-value: cluster-robust normal approximation (needs a reasonable number of clusters; the caller applies the
minimum-cluster rule). CI: percentile bootstrap resampling whole clusters. Both are reported."""
from __future__ import annotations

import numpy as np
from scipy import stats as sps


def aggregate(values, weights, clusters):
    """(S, W) per cluster, NaN values dropped."""
    v, w, c = (np.asarray(a) for a in (values, weights, clusters))
    ok = ~np.isnan(v.astype(float))
    if not ok.any():
        return np.array([]), np.array([])
    _, inv = np.unique(c[ok], return_inverse=True)
    return np.bincount(inv, weights=w[ok] * v[ok]), np.bincount(inv, weights=w[ok])


def ratio_summary(values, weights, clusters, B: int = 2000, seed: int = 0, alpha: float = 0.05) -> dict:
    S, W = aggregate(values, weights, clusters)
    n = len(S)
    if n < 2 or W.sum() <= 0:
        return {"n_clusters": n, "est": np.nan, "lo": np.nan, "hi": np.nan, "se": np.nan, "p": np.nan}
    est = S.sum() / W.sum()
    se = float(np.sqrt(np.sum((S - est * W) ** 2) * n / (n - 1)) / W.sum())
    z = est / se if se > 0 else 0.0
    p = float(2 * sps.norm.sf(abs(z))) if se > 0 else 1.0
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, n, size=(B, n))
    draws = S[idx].sum(axis=1) / W[idx].sum(axis=1)
    return {"n_clusters": int(n), "est": float(est), "lo": float(np.quantile(draws, alpha / 2)),
            "hi": float(np.quantile(draws, 1 - alpha / 2)), "se": se, "p": p}


def contrast_summary(parts: dict, coef: dict, B: int = 2000, seed: int = 0, alpha: float = 0.05) -> dict:
    """Linear contrast of several ratio estimators computed on the SAME clusters.

    parts: name -> (values, weights, clusters). coef: name -> coefficient. Clusters missing from a part
    contribute zero to that part (the cluster is still resampled as a whole)."""
    ids = np.unique(np.concatenate([np.asarray(parts[k][2]) for k in parts]))
    index = {c: i for i, c in enumerate(ids.tolist())}
    n = len(ids)
    SW = {}
    for k, (v, w, c) in parts.items():
        v, w, c = np.asarray(v, float), np.asarray(w, float), np.asarray(c)
        ok = ~np.isnan(v)
        ii = np.array([index[x] for x in c[ok].tolist()], dtype=int)
        SW[k] = (np.bincount(ii, weights=w[ok] * v[ok], minlength=n), np.bincount(ii, weights=w[ok], minlength=n))
    if n < 2 or any(W.sum() <= 0 for _, W in SW.values()):
        return {"n_clusters": n, "est": np.nan, "lo": np.nan, "hi": np.nan, "se": np.nan, "p": np.nan}

    def stat(idx):
        with np.errstate(invalid="ignore", divide="ignore"):
            return _lin(idx)

    def _lin(idx):
        return sum(coef[k] * SW[k][0][idx].sum(axis=-1) / SW[k][1][idx].sum(axis=-1) for k in SW)

    full = np.arange(n)
    est = float(stat(full))
    rng = np.random.default_rng(seed)
    draws = stat(rng.integers(0, n, size=(B, n)))
    se = float(np.nanstd(draws, ddof=1))
    p = float(2 * sps.norm.sf(abs(est / se))) if se > 0 else 1.0
    return {"n_clusters": int(n), "est": est, "lo": float(np.nanquantile(draws, alpha / 2)),
            "hi": float(np.nanquantile(draws, 1 - alpha / 2)), "se": se, "p": p}


# ---------------------------------------------------------------------------------------------------------
# V3 event-level inference for binary outcomes (replaces the V2-A4 "effective-n binomial", audit defect E).
#
# What the V2-A4 method did: rounded the Kish effective number of events to an integer, treated the weighted
# frequency as a binomial count, and called the exact binomial test "exact". That is an approximation: the
# probabilities differ across observations, the weights are unequal, and markets of one event are dependent.
#
# What this does instead, stated exactly:
#   Null model for the p-value: each observation's outcome is Bernoulli(q_i) (the market price is calibrated).
#   Observations of the SAME event are coupled comonotonically (one uniform draw per event: z_i = 1{U_c < q_i}).
#   That is the maximum positive dependence compatible with the marginals, so for the sum of same-sign
#   deviations it gives the largest variance. Mutually exclusive outcomes inside an event have a SMALLER
#   variance, so the test is conservative for them. The p-value is a Monte Carlo test of |D| with the add-one
#   correction (resolution 1/(B+1)); it uses the real q_i and real weights, no rounding.
#   Interval: score-type inversion {d : |D - d| <= 1.96 * SE(d)} where SE(d) uses the same worst-case
#   within-event dependence: SE(d)^2 = sum_c (sum_{i in c} w_i sqrt(r_i (1-r_i)))^2 / W^2 with r_i = q_i + d.
#   For one observation per event and equal weights this is exactly the Wilson score interval. The reported
#   interval is the union with the cluster bootstrap, so it is never narrower than the bootstrap.
# It is conservative, not exact. Nothing here describes it as exact inference.
# ---------------------------------------------------------------------------------------------------------
def event_level_binary(q, z, w, cl, B: int = 4000, seed: int = 0, alpha: float = 0.05, grid: int = 2001) -> dict:
    q, z, w = (np.asarray(a, float) for a in (q, z, w))
    uniq, inv = np.unique(np.asarray(cl), return_inverse=True)
    n = len(uniq)
    W = float(w.sum())
    D = float((w * (z - q)).sum() / W)
    n_eff = float(np.bincount(inv, weights=w).sum() ** 2 / np.sum(np.bincount(inv, weights=w) ** 2))
    # --- interval by inversion over d, worst-case within-event dependence
    zc = float(sps.norm.isf(alpha / 2))
    d = np.linspace(-1.0, 1.0, grid)
    r = np.clip(q[None, :] + d[:, None], 0.0, 1.0)                    # (G, N)
    sig = np.sqrt(r * (1 - r)) * w[None, :]
    cs = np.zeros((grid, n))
    np.add.at(cs.T, inv, sig.T)
    se = np.sqrt((cs ** 2).sum(axis=1)) / W
    inside = np.abs(D - d) <= zc * se + 1e-12
    s_lo, s_hi = (float(d[inside].min()), float(d[inside].max())) if inside.any() else (D, D)
    # --- Monte Carlo test, comonotone coupling inside an event
    rng = np.random.default_rng(seed)
    done = 0
    ge = 0
    chunk = max(1, int(2_000_000 // max(n, 1)))
    while done < B:
        b = min(chunk, B - done)
        U = rng.random((b, n))
        zs = (U[:, inv] < q[None, :]).astype(float)
        Ds = (zs - q[None, :]) @ w / W
        ge += int((np.abs(Ds) >= abs(D) - 1e-12).sum())
        done += b
    p = (ge + 1) / (B + 1)
    boot = ratio_summary(z - q, w, cl, 2000, seed)
    return {"n_clusters": n, "est": D, "lo": min(boot["lo"], s_lo) if np.isfinite(boot["lo"]) else s_lo,
            "hi": max(boot["hi"], s_hi) if np.isfinite(boot["hi"]) else s_hi, "se": boot["se"], "p": float(p),
            "p_robust_normal": boot["p"], "score_lo": s_lo, "score_hi": s_hi, "bootstrap_lo": boot["lo"],
            "bootstrap_hi": boot["hi"], "n_eff_events": n_eff,
            "method": "score-inversion interval and Monte Carlo test, comonotone within-event dependence (conservative, not exact)"}
