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
