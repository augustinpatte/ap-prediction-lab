"""EM2-MF: ridge logistic correction of the market price.

    logit(p_hat) = logit(p_market)                                   offset, coefficient fixed at 1
                 + a + b*x + a_h + b_h*x + c_d + d_d*x                category/horizon corrections, x = logit(p_market)
                 + sum_j beta_j * u_j          (swap-antisymmetric features, u = value / training rms)
                 + sum_k gamma_k * v_k * x     (swap-symmetric features, v = standardised on training)

Every coefficient is pulled toward 0, so with no information the answer is the market price. Uncertainty is the event-cluster
sandwich covariance: it measures how much the coefficients would move with another sample of events, not the randomness of
the outcome itself (that is p(1-p)).
"""
from __future__ import annotations

import hashlib

import numpy as np
import polars as pl

from ..calibration.observations import HORIZONS
from . import features as F
from .data import DOMAINS

CLIP = (0.001, 0.999)
Z_CLIP = 5.0
LAMBDA_GLOBAL = 1.0
STRUCTURE_GRID = (10.0, 100.0)
FEATURE_GRID = (10.0, 30.0, 100.0, 300.0, 1000.0)
HORIZON_NAMES = tuple(HORIZONS)

VARIANTS = {
    'EM2-MF-0': ((), ()),
    'EM2-MF-A': (F.PRICE_ANTI, F.PRICE_SYM),
    'EM2-MF-AX': (F.PRICE_ANTI + F.CROSS_ANTI, F.PRICE_SYM),
}


def sigmoid(z):
    return 1.0 / (1.0 + np.exp(-np.clip(z, -35, 35)))


def fold_of(event_id: str, k: int = 5) -> int:
    return int(hashlib.sha256(str(event_id).encode()).hexdigest(), 16) % k


def newton(Z, offset, y, w, lam, beta=None, iters: int = 50, tol: float = 1e-8):
    beta = np.zeros(Z.shape[1]) if beta is None else beta.copy()
    for _ in range(iters):
        p = sigmoid(offset + Z @ beta)
        g = Z.T @ (w * (y - p)) - lam * beta
        H = (Z.T * (w * p * (1 - p))) @ Z + np.diag(lam)
        step = np.linalg.solve(H, g)
        beta += step
        if np.max(np.abs(step)) < tol:
            break
    return beta


def sandwich(Z, offset, y, w, lam, beta, clusters):
    """H^-1 (sum over events of score score') H^-1."""
    p = sigmoid(offset + Z @ beta)
    H = (Z.T * (w * p * (1 - p))) @ Z + np.diag(lam)
    Hi = np.linalg.inv(H)
    _, idx = np.unique(clusters, return_inverse=True)
    S = np.zeros((idx.max() + 1, Z.shape[1]))
    np.add.at(S, idx, Z * (w * (y - p))[:, None])
    n = S.shape[0]
    meat = S.T @ S * (n / max(n - 1, 1))
    return Hi @ meat @ Hi


class EM2:
    def __init__(self, anti=(), sym=(), name: str = 'EM2-MF'):
        self.anti, self.sym, self.name = tuple(anti), tuple(sym), name
        self.lam_s, self.lam_f = 100.0, 100.0

    @classmethod
    def variant(cls, name: str) -> 'EM2':
        anti, sym = VARIANTS[name]
        return cls(anti, sym, name)

    # -- design -------------------------------------------------------------------------------------
    @staticmethod
    def _matrix(d: pl.DataFrame, names) -> np.ndarray:
        if not names:
            return np.zeros((d.height, 0))
        return np.column_stack([d[n].to_numpy().astype(float) for n in names])

    def _fit_scaler(self, d: pl.DataFrame):
        A, S = self._matrix(d, self.anti), self._matrix(d, self.sym)
        with np.errstate(invalid='ignore'):
            na = np.maximum((~np.isnan(A)).sum(axis=0), 1)
            self.rms = np.sqrt(np.nansum(A ** 2, axis=0) / na)
            ns = np.maximum((~np.isnan(S)).sum(axis=0), 1)
            self.mean = np.nansum(S, axis=0) / ns
            self.sd = np.sqrt(np.nansum((S - self.mean) ** 2, axis=0) / ns)
        self.rms = np.where(self.rms > 1e-9, self.rms, 1.0)
        self.sd = np.where(self.sd > 1e-9, self.sd, 1.0)

    def design(self, d: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        x = F.lg(d['p'].to_numpy().astype(float))
        h, dom = d['horizon'].to_numpy(), d['domain'].to_numpy()
        H = np.column_stack([(h == n).astype(float) for n in HORIZON_NAMES])
        D = np.column_stack([(dom == n).astype(float) for n in DOMAINS])
        A = np.nan_to_num(np.clip(self._matrix(d, self.anti) / self.rms, -Z_CLIP, Z_CLIP), nan=0.0)
        S = np.nan_to_num(np.clip((self._matrix(d, self.sym) - self.mean) / self.sd, -Z_CLIP, Z_CLIP), nan=0.0) * x[:, None]
        return np.column_stack([np.ones_like(x), x, H, H * x[:, None], D, D * x[:, None], A, S]), x

    def names(self) -> list[str]:
        return (['intercept', 'slope'] + [f'h:{n}' for n in HORIZON_NAMES] + [f'h:{n}*x' for n in HORIZON_NAMES]
                + [f'd:{n}' for n in DOMAINS] + [f'd:{n}*x' for n in DOMAINS] + list(self.anti) + [f'{n}*x' for n in self.sym])

    def penalty(self, lam_s: float, lam_f: float) -> np.ndarray:
        n_struct = 2 * len(HORIZON_NAMES) + 2 * len(DOMAINS)
        return np.concatenate([[LAMBDA_GLOBAL, LAMBDA_GLOBAL], np.full(n_struct, lam_s), np.full(len(self.anti) + len(self.sym), lam_f)])

    # -- fit ----------------------------------------------------------------------------------------
    def select(self, d: pl.DataFrame, w: np.ndarray):
        """Penalties by event-grouped 5-fold cross-validation INSIDE the training rows. The scaler is refitted per fold."""
        y = d['y'].to_numpy()
        folds = np.array([fold_of(e) for e in d['event_id'].to_list()])
        grid = [(s, f) for s in STRUCTURE_GRID for f in (FEATURE_GRID if self.anti or self.sym else FEATURE_GRID[:1])]
        loss = np.zeros(len(grid))
        for k in range(5):
            tr, te = folds != k, folds == k
            if not te.any() or tr.sum() < 100:
                continue
            m = EM2(self.anti, self.sym)
            dtr, dte = d.filter(pl.Series(tr)), d.filter(pl.Series(te))
            m._fit_scaler(dtr)
            Ztr, otr = m.design(dtr)
            Zte, ote = m.design(dte)
            beta = None
            for g, (lam_s, lam_f) in enumerate(grid):
                beta = newton(Ztr, otr, y[tr], w[tr], m.penalty(lam_s, lam_f), beta, tol=1e-6)
                p = np.clip(sigmoid(ote + Zte @ beta), *CLIP)
                loss[g] -= float(np.sum(w[te] * (y[te] * np.log(p) + (1 - y[te]) * np.log(1 - p))))
        self.lam_s, self.lam_f = grid[int(np.argmin(loss))]
        return self

    def fit(self, d: pl.DataFrame, w: np.ndarray, select: bool = True) -> 'EM2':
        if select:
            self.select(d, w)
        self._fit_scaler(d)
        Z, offset = self.design(d)
        y = d['y'].to_numpy()
        lam = self.penalty(self.lam_s, self.lam_f)
        self.beta = newton(Z, offset, y, w, lam)
        self.sigma = sandwich(Z, offset, y, w, lam, self.beta, d['event_id'].to_numpy())
        self.n_train, self.n_events = d.height, d['event_id'].n_unique()
        return self

    def predict(self, d: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        Z, offset = self.design(d)
        p = np.clip(sigmoid(offset + Z @ self.beta), *CLIP)
        var = np.einsum('ij,jk,ik->i', Z, self.sigma, Z)
        return p, p * (1 - p) * np.sqrt(np.maximum(var, 0.0))

    # -- serialization --------------------------------------------------------------------------------
    def state(self) -> dict:
        return {'name': self.name, 'feature_version': F.VERSION, 'anti': list(self.anti), 'sym': list(self.sym),
                'lam_s': self.lam_s, 'lam_f': self.lam_f, 'rms': self.rms.tolist(), 'mean': self.mean.tolist(), 'sd': self.sd.tolist(),
                'beta': self.beta.tolist(), 'sigma': self.sigma.tolist(), 'terms': self.names(),
                'n_train': self.n_train, 'n_events': self.n_events}

    @classmethod
    def from_state(cls, st: dict) -> 'EM2':
        if st['feature_version'] != F.VERSION:
            raise ValueError('model was fitted on another feature version')
        m = cls(st['anti'], st['sym'], st['name'])
        m.lam_s, m.lam_f = st['lam_s'], st['lam_f']
        for k in ('rms', 'mean', 'sd', 'beta', 'sigma'):
            setattr(m, k, np.array(st[k], float))
        m.n_train, m.n_events = st['n_train'], st['n_events']
        if m.names() != st['terms']:
            raise ValueError('stored terms do not match the model design')
        return m


class FlowCorrection:
    """EM2-MF-AF: flow features on top of an out-of-sample EM2-MF-A probability (its logit is the offset). No intercept."""

    def __init__(self):
        self.core = EM2(F.FLOW_ANTI, F.FLOW_SYM, 'EM2-MF-AF')

    def _design(self, d):
        c = self.core
        x = F.lg(d['p'].to_numpy().astype(float))
        A = np.nan_to_num(np.clip(c._matrix(d, c.anti) / c.rms, -Z_CLIP, Z_CLIP), nan=0.0)
        S = np.nan_to_num(np.clip((c._matrix(d, c.sym) - c.mean) / c.sd, -Z_CLIP, Z_CLIP), nan=0.0) * x[:, None]
        return np.column_stack([A, S]), F.lg(d['p_base'].to_numpy().astype(float))

    def fit(self, d, w):
        y = d['y'].to_numpy()
        folds = np.array([fold_of(e) for e in d['event_id'].to_list()])
        k = len(self.core.anti) + len(self.core.sym)
        loss = np.zeros(len(FEATURE_GRID))
        for f in range(5):
            tr, te = folds != f, folds == f
            if not te.any() or tr.sum() < 20:
                continue
            self.core._fit_scaler(d.filter(pl.Series(tr)))
            Ztr, otr = self._design(d.filter(pl.Series(tr)))
            Zte, ote = self._design(d.filter(pl.Series(te)))
            for g, lam in enumerate(FEATURE_GRID):
                beta = newton(Ztr, otr, y[tr], w[tr], np.full(k, lam))
                p = np.clip(sigmoid(ote + Zte @ beta), *CLIP)
                loss[g] -= float(np.sum(w[te] * (y[te] * np.log(p) + (1 - y[te]) * np.log(1 - p))))
        self.lam = FEATURE_GRID[int(np.argmin(loss))]
        self.core._fit_scaler(d)
        Z, offset = self._design(d)
        self.beta = newton(Z, offset, y, w, np.full(k, self.lam))
        return self

    def predict(self, d):
        Z, offset = self._design(d)
        return np.clip(sigmoid(offset + Z @ self.beta), *CLIP)


NL_PARAMS = {'objective': 'binary', 'num_leaves': 7, 'max_depth': 3, 'learning_rate': 0.02, 'min_data_in_leaf': 500,
             'lambda_l2': 10.0, 'seed': 0, 'deterministic': True, 'force_row_wise': True, 'num_threads': 1, 'verbosity': -1,
             'boost_from_average': False}
NL_ROUNDS = 200


class Nonlinear:
    """EM2-MF-NL: small boosted trees starting from the market logit. Fixed parameters, never tuned. Predictive only."""

    def _X(self, d):
        anti, sym = VARIANTS['EM2-MF-AX']
        x = F.lg(d['p'].to_numpy().astype(float))
        h = np.array([np.log(HORIZONS[n]) for n in d['horizon'].to_list()])
        dom = np.array([DOMAINS.index(n) for n in d['domain'].to_list()], float)
        return np.column_stack([x, h, dom, EM2._matrix(d, anti), EM2._matrix(d, sym)]), x

    def fit(self, d, w):
        import lightgbm as lgb
        X, x = self._X(d)
        data = lgb.Dataset(X, label=d['y'].to_numpy(), weight=w, init_score=x, categorical_feature=[2], free_raw_data=True)
        self.booster = lgb.train(NL_PARAMS, data, num_boost_round=NL_ROUNDS)
        return self

    def predict(self, d):
        X, x = self._X(d)
        return np.clip(sigmoid(x + self.booster.predict(X, raw_score=True)), *CLIP)
