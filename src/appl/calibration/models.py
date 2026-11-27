"""Calibration models. Every model is fitted on DEVELOPMENT observations only and then frozen.

identity       p_hat = p
logistic       logit(p_hat) = a + b logit(p), ridge pulling (a, b) toward (0, 1)
isotonic       monotone non-decreasing map (pool adjacent violators), weighted
hierarchical   logistic with category-specific (a_c, b_c) shrunk toward the global pair (ridge lambda by
               5-fold event-grouped cross-validation on development)
regime         logistic plus standardized volatility and activity terms (point-in-time features)
"""
from __future__ import annotations

import numpy as np
from sklearn.isotonic import IsotonicRegression

from ..statistics.core import clip_p, logit, sigmoid

CLIP = (0.001, 0.999)


def _ridge_logistic(X, y, w, lam, prior, iters: int = 100):
    k = X.shape[1]
    beta = prior.copy()
    for _ in range(iters):
        p = sigmoid(X @ beta)
        g = X.T @ (w * (y - p)) - lam * (beta - prior)
        H = -(X.T * (w * p * (1 - p))) @ X - np.diag(lam)
        step = np.linalg.solve(H, g)
        beta = beta - step
        if np.max(np.abs(step)) < 1e-9:
            break
    return beta


class Identity:
    name = "identity"

    def fit(self, d, w):
        return self

    def predict(self, d):
        return np.clip(d["p"].to_numpy(), *CLIP)


class Logistic:
    name = "logistic"

    def __init__(self, lam: float = 1.0):
        self.lam = lam

    def fit(self, d, w):
        x = logit(d["p"].to_numpy())
        X = np.column_stack([np.ones_like(x), x])
        self.beta = _ridge_logistic(X, d["y"].to_numpy(), w, np.array([self.lam, self.lam]), np.array([0.0, 1.0]))
        return self

    def predict(self, d):
        x = logit(d["p"].to_numpy())
        return np.clip(sigmoid(self.beta[0] + self.beta[1] * x), *CLIP)


class Isotonic:
    name = "isotonic"

    def fit(self, d, w):
        self.iso = IsotonicRegression(y_min=CLIP[0], y_max=CLIP[1], increasing=True, out_of_bounds="clip")
        self.iso.fit(d["p"].to_numpy(), d["y"].to_numpy(), sample_weight=w)
        return self

    def predict(self, d):
        return np.clip(self.iso.predict(d["p"].to_numpy()), *CLIP)


class Hierarchical:
    name = "hierarchical"
    LAMBDAS = (0.1, 1.0, 10.0, 100.0)

    def _design(self, d):
        x = logit(d["p"].to_numpy())
        cats = d["category"].to_numpy()
        K = len(self.cats)
        X = np.zeros((len(x), 2 + 2 * K))
        X[:, 0], X[:, 1] = 1.0, x
        for j, c in enumerate(self.cats):
            m = cats == c
            X[m, 2 + j] = 1.0
            X[m, 2 + K + j] = x[m]
        return X

    def _fit(self, d, w, lam_c):
        K = len(self.cats)
        lam = np.array([1.0, 1.0] + [lam_c] * (2 * K))
        prior = np.array([0.0, 1.0] + [0.0] * (2 * K))
        return _ridge_logistic(self._design(d), d["y"].to_numpy(), w, lam, prior)

    def fit(self, d, w):
        self.cats = sorted(set(d["category"].to_list()))
        ev = d["event_id"].to_numpy()
        uniq = np.unique(ev)
        folds = {e: i % 5 for i, e in enumerate(sorted(uniq.tolist(), key=lambda s: hash_str(s)))}
        fold = np.array([folds[e] for e in ev.tolist()])
        best, best_ll = self.LAMBDAS[1], np.inf
        y = d["y"].to_numpy()
        for lam in self.LAMBDAS:
            ll = 0.0
            for f in range(5):
                tr, te = fold != f, fold == f
                if te.sum() == 0 or tr.sum() == 0:
                    continue
                beta = self._fit(d.filter(_mask(tr)), w[tr], lam)
                p = clip_p(sigmoid(self._design(d.filter(_mask(te))) @ beta))
                ll += float(-(w[te] * (y[te] * np.log(p) + (1 - y[te]) * np.log(1 - p))).sum())
            if ll < best_ll:
                best, best_ll = lam, ll
        self.lam_c = best
        self.beta = self._fit(d, w, best)
        return self

    def predict(self, d):
        known = np.isin(d["category"].to_numpy(), self.cats)
        X = self._design(d)
        p = sigmoid(X @ self.beta)
        # a category never seen in development falls back to the global pair
        x = logit(d["p"].to_numpy())
        pg = sigmoid(self.beta[0] + self.beta[1] * x)
        return np.clip(np.where(known, p, pg), *CLIP)


class Regime:
    name = "regime"

    def _feats(self, d):
        v = d["vol_72h"].to_numpy().astype(float)
        a = d["actfrac_72h"].to_numpy().astype(float)
        miss = np.isnan(v) | np.isnan(a)
        return v, a, miss

    def fit(self, d, w):
        v, a, miss = self._feats(d)
        self.mu_v, self.sd_v = np.nanmean(v), max(np.nanstd(v), 1e-9)
        self.mu_a, self.sd_a = np.nanmean(a), max(np.nanstd(a), 1e-9)
        X = self._design(d)
        k = X.shape[1]
        prior = np.zeros(k)
        prior[1] = 1.0
        self.beta = _ridge_logistic(X, d["y"].to_numpy(), w, np.full(k, 1.0), prior)
        return self

    def _design(self, d):
        v, a, miss = self._feats(d)
        x = logit(d["p"].to_numpy())
        zv = np.where(miss, 0.0, (v - self.mu_v) / self.sd_v)
        za = np.where(miss, 0.0, (a - self.mu_a) / self.sd_a)
        return np.column_stack([np.ones_like(x), x, zv, za, zv * x, za * x, miss.astype(float)])

    def predict(self, d):
        return np.clip(sigmoid(self._design(d) @ self.beta), *CLIP)


def hash_str(s: str) -> str:
    import hashlib
    return hashlib.sha256(s.encode()).hexdigest()


def _mask(m):
    import polars as pl
    return pl.Series(m)


MODELS = {"identity": Identity, "logistic": Logistic, "isotonic": Isotonic, "hierarchical": Hierarchical,
          "regime": Regime}


# ---------------------------------------------------------------------------------------------------------
# Serialization (audit defect G). A fitted model is fully described by plain JSON: coefficients, category
# encodings, standardization constants, the isotonic breakpoints, the clip range. Loading rebuilds an object
# whose predictions are bit-identical to the fitted one on the same inputs.
# ---------------------------------------------------------------------------------------------------------
def _arr(x):
    return None if x is None else np.asarray(x, float).tolist()


def model_state(m) -> dict:
    st = {"name": m.name, "clip": list(CLIP)}
    if m.name == "logistic":
        st.update(lam=m.lam, beta=_arr(m.beta))
    elif m.name == "isotonic":
        st.update(x=_arr(m.iso.X_thresholds_), y=_arr(m.iso.y_thresholds_))
    elif m.name == "hierarchical":
        st.update(cats=list(m.cats), beta=_arr(m.beta), lam_c=float(m.lam_c))
    elif m.name == "regime":
        st.update(mu_v=float(m.mu_v), sd_v=float(m.sd_v), mu_a=float(m.mu_a), sd_a=float(m.sd_a), beta=_arr(m.beta))
    elif m.name != "identity":
        raise ValueError(f"cannot serialize model {m.name}")
    return st


def model_from_state(st: dict):
    name = st["name"]
    m = MODELS[name]()
    if name == "logistic":
        m.lam, m.beta = st["lam"], np.asarray(st["beta"], float)
    elif name == "isotonic":
        m.iso = _FrozenIsotonic(np.asarray(st["x"], float), np.asarray(st["y"], float))
    elif name == "hierarchical":
        m.cats, m.beta, m.lam_c = list(st["cats"]), np.asarray(st["beta"], float), st["lam_c"]
    elif name == "regime":
        m.mu_v, m.sd_v, m.mu_a, m.sd_a = st["mu_v"], st["sd_v"], st["mu_a"], st["sd_a"]
        m.beta = np.asarray(st["beta"], float)
    return m


class _FrozenIsotonic:
    """Piecewise-linear interpolation through the stored breakpoints, clipped outside (sklearn's rule)."""

    def __init__(self, x, y):
        self.x, self.y = x, y

    def predict(self, p):
        return np.interp(np.asarray(p, float), self.x, self.y)
