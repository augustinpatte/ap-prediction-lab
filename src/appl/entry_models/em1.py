"""EM1 / EM2: continuous probability-adjustment models (preregistration_v3.yaml, entry_models).

    logit(p_hat) = a + b * logit(p) + c_category [+ g1*zvol + g2*zact + g3*zvol*logit(p) + g4*zact*logit(p) + g5*missing]

Fitted per decision horizon by weighted ridge logistic regression. The ridge pulls (a, b) toward (0, 1) (the market
price is the prior), category effects and regime terms toward 0. The category ridge strength is chosen by 5-fold
event-grouped cross-validation INSIDE the training rows. Once fitted the model is a handful of numbers (state()).

Uncertainty: the delta method with the penalized inverse Hessian, Sigma = (X'WX + L)^-1, gives
    se(p_hat) = p_hat (1 - p_hat) sqrt(x' Sigma x).
It is an approximation (weights are event weights, within-event dependence is not modelled by it); an event-cluster
bootstrap check is available in pipeline checks. Predictions are deterministic given the state.
"""
from __future__ import annotations

import hashlib

import numpy as np
import polars as pl

from ..statistics.core import clip_p, logit, sigmoid

P_MIN, P_MAX = 0.02, 0.98
LAMBDAS = (0.1, 1.0, 10.0, 100.0)
CLIP = (0.001, 0.999)


def _fold(event_id: str, k: int = 5) -> int:
    return int(hashlib.sha256(event_id.encode()).hexdigest(), 16) % k


def _ridge_fit(X, y, w, lam, prior, iters: int = 100):
    beta = prior.copy()
    for _ in range(iters):
        p = sigmoid(X @ beta)
        g = X.T @ (w * (y - p)) - lam * (beta - prior)
        H = -(X.T * (w * p * (1 - p))) @ X - np.diag(lam)
        step = np.linalg.solve(H, g)
        beta = beta - step
        if np.max(np.abs(step)) < 1e-10:
            break
    p = sigmoid(X @ beta)
    Hn = (X.T * (w * p * (1 - p))) @ X + np.diag(lam)
    return beta, np.linalg.inv(Hn)


class EM1:
    def __init__(self, regime: bool = False, lam_ab: float = 1.0):
        self.regime, self.lam_ab = regime, lam_ab
        self.name = "em2" if regime else "em1"
        self.fitted = False

    # -- design ----------------------------------------------------------------------------------------
    def _regime_cols(self, d: pl.DataFrame, x: np.ndarray):
        v = d["vol_72h"].to_numpy().astype(float)
        a = d["actfrac_72h"].to_numpy().astype(float)
        miss = np.isnan(v) | np.isnan(a)
        zv = np.where(miss, 0.0, (v - self.mu_v) / self.sd_v)
        za = np.where(miss, 0.0, (a - self.mu_a) / self.sd_a)
        return np.column_stack([zv, za, zv * x, za * x, miss.astype(float)])

    def _design(self, d: pl.DataFrame) -> np.ndarray:
        x = logit(d["p"].to_numpy())
        cats = d["category"].to_numpy()
        C = np.zeros((len(x), len(self.cats)))
        for j, c in enumerate(self.cats):
            C[:, j] = (cats == c)
        cols = [np.ones_like(x), x, C]
        if self.regime:
            cols.append(self._regime_cols(d, x))
        return np.column_stack([c if c.ndim == 2 else c[:, None] for c in cols])

    def _penalty(self, lam_c: float, k_extra: int):
        K = len(self.cats)
        lam = np.concatenate([[self.lam_ab, self.lam_ab], np.full(K, lam_c), np.full(k_extra, 1.0)])
        prior = np.concatenate([[0.0, 1.0], np.zeros(K), np.zeros(k_extra)])
        return lam, prior

    # -- fit -------------------------------------------------------------------------------------------
    def fit(self, d: pl.DataFrame, w: np.ndarray) -> "EM1":
        self.cats = sorted(set(d["category"].to_list()))
        if self.regime:
            v, a = d["vol_72h"].to_numpy().astype(float), d["actfrac_72h"].to_numpy().astype(float)
            self.mu_v, self.sd_v = float(np.nanmean(v)), max(float(np.nanstd(v)), 1e-9)
            self.mu_a, self.sd_a = float(np.nanmean(a)), max(float(np.nanstd(a)), 1e-9)
        k_extra = 5 if self.regime else 0
        y = d["y"].to_numpy()
        X = self._design(d)
        folds = np.array([_fold(e) for e in d["event_id"].to_list()])
        best, best_ll = LAMBDAS[1], np.inf
        for lam_c in LAMBDAS:
            lam, prior = self._penalty(lam_c, k_extra)
            ll = 0.0
            for f in range(5):
                tr, te = folds != f, folds == f
                if te.sum() == 0 or tr.sum() < 10:
                    continue
                beta, _ = _ridge_fit(X[tr], y[tr], w[tr], lam, prior)
                p = clip_p(sigmoid(X[te] @ beta))
                ll += float(-(w[te] * (y[te] * np.log(p) + (1 - y[te]) * np.log(1 - p))).sum())
            if ll < best_ll:
                best, best_ll = lam_c, ll
        self.lam_c = best
        lam, prior = self._penalty(best, k_extra)
        self.beta, self.sigma = _ridge_fit(X, y, w, lam, prior)
        self.n_train, self.fitted = int(len(y)), True
        return self

    # -- predict ---------------------------------------------------------------------------------------
    def predict(self, d: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        """(p_hat, se). Categories not seen in training get a zero category effect (flagged by in_range)."""
        X = self._design(d)
        z = X @ self.beta
        p = np.clip(sigmoid(z), *CLIP)
        var = np.einsum("ij,jk,ik->i", X, self.sigma, X)
        return p, p * (1 - p) * np.sqrt(np.maximum(var, 0.0))

    def in_range(self, d: pl.DataFrame) -> np.ndarray:
        p = d["p"].to_numpy()
        return (p >= P_MIN) & (p <= P_MAX) & np.isin(d["category"].to_numpy(), self.cats)

    # -- serialization ---------------------------------------------------------------------------------
    def state(self) -> dict:
        st = {"name": self.name, "regime": self.regime, "lam_ab": self.lam_ab, "lam_c": self.lam_c, "cats": list(self.cats),
              "beta": self.beta.tolist(), "sigma": self.sigma.tolist(), "n_train": self.n_train,
              "valid_p_range": [P_MIN, P_MAX], "clip": list(CLIP)}
        if self.regime:
            st.update(mu_v=self.mu_v, sd_v=self.sd_v, mu_a=self.mu_a, sd_a=self.sd_a)
        return st

    @classmethod
    def from_state(cls, st: dict) -> "EM1":
        m = cls(regime=st["regime"], lam_ab=st["lam_ab"])
        m.lam_c, m.cats = st["lam_c"], list(st["cats"])
        m.beta, m.sigma, m.n_train, m.fitted = np.array(st["beta"]), np.array(st["sigma"]), st["n_train"], True
        if m.regime:
            m.mu_v, m.sd_v, m.mu_a, m.sd_a = st["mu_v"], st["sd_v"], st["mu_a"], st["sd_a"]
        return m


class Bundle:
    """One EM per decision horizon."""

    def __init__(self, regime: bool = False):
        self.regime = regime
        self.models: dict[str, EM1] = {}

    def fit(self, d: pl.DataFrame, weight_fn, min_rows: int = 60) -> "Bundle":
        for h in sorted(set(d["horizon"].to_list())):
            dh = d.filter(pl.col("horizon") == h)
            if dh.height >= min_rows:
                self.models[h] = EM1(self.regime).fit(dh, weight_fn(dh))
        return self

    def state(self) -> dict:
        return {h: m.state() for h, m in sorted(self.models.items())}

    @classmethod
    def from_state(cls, st: dict) -> "Bundle":
        b = cls(regime=any(s["regime"] for s in st.values()) if st else False)
        b.models = {h: EM1.from_state(s) for h, s in st.items()}
        return b
