"""Inference with the event cluster as the unit."""
from __future__ import annotations

from itertools import combinations

import numpy as np
from scipy import stats as sps


def cluster_means(values, clusters) -> tuple[np.ndarray, np.ndarray]:
    """(unique clusters, mean of values inside each), ignoring NaN values."""
    v = np.asarray(values, dtype=float)
    c = np.asarray(clusters)
    ok = ~np.isnan(v)
    v, c = v[ok], c[ok]
    if v.size == 0:
        return np.array([]), np.array([])
    uniq, inv = np.unique(c, return_inverse=True)
    return uniq, np.bincount(inv, weights=v) / np.bincount(inv)


def causal_weights(clusters, m: float = 10.0) -> np.ndarray:
    """w_i = m / (m + number of EARLIER signals in the same cluster). Input must be in time order.

    Why not give every cluster equal weight? Dividing by a cluster's total signal count makes a
    signal's weight depend on how many signals fire LATER, which depends on the future price path.
    On efficient synthetic markets that produced a +2.5c fake momentum edge (see
    docs/methodology.md). A weight that is known when the signal fires keeps E[sum w*edge] = 0
    under the null, while still stopping very busy events from dominating."""
    seen: dict = {}
    out = np.empty(len(clusters))
    for i, c in enumerate(np.asarray(clusters).tolist()):
        n = seen.get(c, 0)
        out[i] = m / (m + n)
        seen[c] = n + 1
    return out


def cluster_sums(values, clusters, weights) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(unique clusters, S = sum w*v, W = sum w) per cluster, ignoring NaN values."""
    v = np.asarray(values, dtype=float)
    c = np.asarray(clusters)
    w = np.asarray(weights, dtype=float)
    ok = ~np.isnan(v)
    if not ok.any():
        return np.array([]), np.array([]), np.array([])
    uniq, inv = np.unique(c[ok], return_inverse=True)
    return uniq, np.bincount(inv, weights=w[ok] * v[ok]), np.bincount(inv, weights=w[ok])


def weighted_mean(values, clusters, weights) -> float:
    _, s, w = cluster_sums(values, clusters, weights)
    return float(s.sum() / w.sum()) if s.size else np.nan


def ratio_bootstrap_ci(s: np.ndarray, w: np.ndarray, resamples: int = 2000, seed: int = 0, alpha: float = 0.05):
    """Percentile CI of sum(S)/sum(W), resampling whole clusters."""
    if len(s) < 2:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(s), size=(resamples, len(s)))
    draws = s[idx].sum(axis=1) / w[idx].sum(axis=1)
    return (float(np.quantile(draws, alpha / 2)), float(np.quantile(draws, 1 - alpha / 2)))


def ratio_mde(s: np.ndarray, w: np.ndarray, power: float = 0.8, alpha: float = 0.05) -> float:
    if len(s) < 2:
        return np.nan
    est = s.sum() / w.sum()
    se = np.std(s - est * w, ddof=1) * np.sqrt(len(s)) / w.sum()
    return float((sps.norm.ppf(1 - alpha / 2) + sps.norm.ppf(power)) * se)


def bootstrap_ci(cm: np.ndarray, resamples: int = 2000, seed: int = 0, alpha: float = 0.05):
    """Percentile CI for the mean of cluster means (resampling whole clusters)."""
    cm = np.asarray(cm, dtype=float)
    if cm.size < 2:
        return (np.nan, np.nan)
    rng = np.random.default_rng(seed)
    draws = cm[rng.integers(0, cm.size, size=(resamples, cm.size))].mean(axis=1)
    return (float(np.quantile(draws, alpha / 2)), float(np.quantile(draws, 1 - alpha / 2)))


def sign_flip_pvalue(cm: np.ndarray, permutations: int = 4000, seed: int = 0, alternative: str = "two-sided") -> float:
    """Randomization test of mean == 0, flipping the sign of whole clusters.
    Assumes cluster effects are symmetric under the null. Binary payoffs far from 50% are skewed,
    so the test is only approximate there."""
    cm = np.asarray(cm, dtype=float)
    if cm.size < 2:
        return np.nan
    rng = np.random.default_rng(seed)
    obs = cm.mean()
    signs = rng.integers(0, 2, size=(permutations, cm.size)) * 2 - 1
    null = (signs * cm).mean(axis=1)
    if alternative == "greater":
        hits = np.sum(null >= obs - 1e-12)
    elif alternative == "two-sided":
        hits = np.sum(np.abs(null) >= abs(obs) - 1e-12)
    else:
        raise ValueError(alternative)
    return float((hits + 1) / (permutations + 1))


def benjamini_hochberg(pvalues) -> np.ndarray:
    """BH adjusted q-values. NaN p-values stay NaN and do not count as tests."""
    p = np.asarray(pvalues, dtype=float)
    q = np.full(p.shape, np.nan)
    idx = np.flatnonzero(~np.isnan(p))
    m = idx.size
    if m == 0:
        return q
    order = idx[np.argsort(p[idx], kind="stable")]
    adj = p[order] * m / np.arange(1, m + 1)
    adj = np.minimum.accumulate(adj[::-1])[::-1]
    q[order] = np.minimum(adj, 1.0)
    return q


def mde(cm: np.ndarray, power: float = 0.8, alpha: float = 0.05) -> float:
    """Minimum effect detectable with the observed between-cluster dispersion (normal approx.)."""
    cm = np.asarray(cm, dtype=float)
    if cm.size < 2:
        return np.nan
    z = sps.norm.ppf(1 - alpha / 2) + sps.norm.ppf(power)
    return float(z * cm.std(ddof=1) / np.sqrt(cm.size))


def sharpe(x: np.ndarray) -> float:
    x = np.asarray(x, dtype=float)
    if x.size < 2:
        return np.nan
    sd = x.std(ddof=1)
    return float(x.mean() / sd) if sd > 0 else np.nan


def deflated_sharpe(returns: np.ndarray, all_trial_sharpes: np.ndarray) -> dict:
    """Bailey & Lopez de Prado (2014). `returns` are per-cluster returns of the selected strategy.
    Number of trials is the raw experiment count; correlated trials make this conservative."""
    r = np.asarray(returns, dtype=float)
    trials = np.asarray(all_trial_sharpes, dtype=float)
    trials = trials[~np.isnan(trials)]
    n, N = r.size, trials.size
    if n < 10 or N < 2:
        return {"dsr": np.nan, "reason": "too few observations or trials"}
    sr = sharpe(r)
    var = trials.var(ddof=1)
    gamma = 0.5772156649015329
    sr0 = np.sqrt(var) * ((1 - gamma) * sps.norm.ppf(1 - 1 / N) + gamma * sps.norm.ppf(1 - 1 / (N * np.e)))
    skew, kurt = float(sps.skew(r)), float(sps.kurtosis(r, fisher=False))
    denom = 1 - skew * sr + (kurt - 1) / 4 * sr ** 2
    if denom <= 0:
        return {"dsr": np.nan, "reason": "non-positive variance term"}
    z = (sr - sr0) * np.sqrt(n - 1) / np.sqrt(denom)
    return {"dsr": float(sps.norm.cdf(z)), "sharpe_per_cluster": float(sr), "expected_max_sharpe_null": float(sr0),
            "n_clusters": int(n), "n_trials": int(N)}


def pbo_cscv(matrix: np.ndarray, n_blocks: int = 10) -> dict:
    """Probability of Backtest Overfitting. `matrix` is (time-ordered observations x strategies)."""
    m = np.asarray(matrix, dtype=float)
    T, N = m.shape
    if N < 2 or T < n_blocks * 2:
        return {"pbo": np.nan, "reason": "matrix too small"}
    blocks = np.array_split(np.arange(T), n_blocks)
    logits = []
    for combo in combinations(range(n_blocks), n_blocks // 2):
        ins = np.concatenate([blocks[i] for i in combo])
        oos = np.concatenate([blocks[i] for i in range(n_blocks) if i not in combo])

        def sr(sub):
            sd = sub.std(axis=0, ddof=1)
            return np.where(sd > 0, sub.mean(axis=0) / np.where(sd > 0, sd, 1), 0.0)

        best = int(np.argmax(sr(m[ins])))
        s_oos = sr(m[oos])
        rank = (np.sum(s_oos < s_oos[best]) + 0.5 * np.sum(s_oos == s_oos[best]) + 0.5) / (N + 1)
        rank = min(max(rank, 1 / (N + 1)), N / (N + 1))
        logits.append(np.log(rank / (1 - rank)))
    logits = np.array(logits)
    return {"pbo": float(np.mean(logits <= 0)), "n_splits": int(logits.size), "n_strategies": int(N),
            "n_observations": int(T)}


# ---- probability scoring -------------------------------------------------

def clip_p(p):
    return np.clip(np.asarray(p, dtype=float), 1e-4, 1 - 1e-4)


def logit(p):
    p = clip_p(p)
    return np.log(p / (1 - p))


def sigmoid(z):
    from scipy.special import expit      # no overflow warning for large |z|
    return expit(np.asarray(z, dtype=float))


def brier(p, y):
    return (np.asarray(p, dtype=float) - np.asarray(y, dtype=float)) ** 2


def log_loss_terms(p, y):
    p, y = clip_p(p), np.asarray(y, dtype=float)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def reliability(p, y, weights=None, bins: int = 10) -> list[dict]:
    p, y = np.asarray(p, float), np.asarray(y, float)
    w = np.ones_like(p) if weights is None else np.asarray(weights, float)
    which = np.minimum((p * bins).astype(int), bins - 1)
    out = []
    for b in range(bins):
        m = which == b
        if m.sum() == 0:
            continue
        ws = w[m].sum()
        out.append({"bin": b, "n": int(m.sum()), "weight": float(ws),
                    "mean_p": float((w[m] * p[m]).sum() / ws), "freq": float((w[m] * y[m]).sum() / ws)})
    return out


def ece(table: list[dict]) -> float:
    total = sum(r["weight"] for r in table)
    return float(sum(r["weight"] * abs(r["mean_p"] - r["freq"]) for r in table) / total) if total else np.nan


def inverse_cluster_weights(clusters) -> np.ndarray:
    _, inv = np.unique(np.asarray(clusters), return_inverse=True)
    return 1.0 / np.bincount(inv)[inv]


def fit_shift(offset_logit: np.ndarray, d: np.ndarray, y: np.ndarray, w: np.ndarray, ridge: float = 1.0) -> float:
    """One-parameter model p = sigmoid(logit(market) + beta * d), ridge-penalized weighted MLE."""
    beta = 0.0
    for _ in range(50):
        p = sigmoid(offset_logit + beta * d)
        grad = np.sum(w * d * (y - p)) - ridge * beta
        hess = -np.sum(w * d * d * p * (1 - p)) - ridge
        step = grad / hess
        beta -= step
        if abs(step) < 1e-10:
            break
    return float(beta)
