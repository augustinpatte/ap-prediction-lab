"""Continuous-horizon corrections of the market price (config/preregistration_continuous_3.yaml).

    logit(p_hat) = x + Z beta,   x = logit(p_market),   u = hours to the scheduled end,   L = (ln u - ln 24) / ln 30

The offset is fixed at 1 x and every coefficient is penalised toward 0: with no information the answer is the market price.
Standard errors are the event-cluster sandwich (model error only; the outcome's own p(1-p) is not included).
"""
from __future__ import annotations

import math

import numpy as np
import polars as pl

from ..em2 import features as F
from ..em2 import model as EM
from .data import BIN_EDGES_H, BINS

CATEGORIES = ('crypto', 'politics', 'weather', 'pop-culture', 'tech', 'finance', 'economy', 'geopolitics', 'other')
CANDIDATES = ('CT-A', 'CT-B', 'CT-C', 'CT-D')
CLIP = (0.001, 0.999)
KNOTS_H = (1.0, 6.0, 24.0, 168.0, 720.0)
LN30 = math.log(30.0)
BANDS = (math.log(0.75 / 0.25), math.log(0.90 / 0.10))


def scaled_log_hours(u) -> np.ndarray:
    return (np.log(np.asarray(u, float)) - math.log(24.0)) / LN30


def spline_terms(u) -> np.ndarray:
    """The three nonlinear terms of a natural cubic spline in scaled log hours (linear beyond the outer knots)."""
    s = scaled_log_hours(u)
    k = scaled_log_hours(KNOTS_H)
    last = len(k) - 1
    d = lambda j: (np.maximum(s - k[j], 0.0) ** 3 - np.maximum(s - k[last], 0.0) ** 3) / (k[last] - k[j])
    return np.column_stack([d(j) - d(last - 1) for j in range(last - 1)])


def band(x, m: float) -> np.ndarray:
    return np.sign(x) * np.maximum(np.abs(x) - m, 0.0)


def bin_index(u) -> np.ndarray:
    return np.clip(np.searchsorted(BIN_EDGES_H, np.asarray(u, float), side='right') - 1, 0, len(BINS) - 1)


def supported(frame: pl.DataFrame, cells: dict) -> np.ndarray:
    """True where the (category, bin) cell of the row is in the registered support list."""
    b = bin_index(frame['u'].to_numpy())
    return np.array([BINS[i] in cells.get(c, ()) for c, i in zip(frame['category'].to_list(), b)], dtype=bool)


class Horizon:
    def __init__(self, name: str):
        if name not in CANDIDATES + ('S0',):
            raise ValueError(f'unknown candidate {name}')
        self.name = name
        self.anti = F.PRICE_ANTI + F.CROSS_ANTI if name == 'CT-D' else ()
        self.sym = F.PRICE_SYM if name == 'CT-D' else ()
        self.lam_s, self.lam_c, self.lam_f = 100.0, 100.0, 100.0

    # -- design ------------------------------------------------------------------------------------------------------------
    def _scaler(self, d: pl.DataFrame):
        core = EM.EM2(self.anti, self.sym)
        core._fit_scaler(d)
        self.rms, self.mean, self.sd = core.rms, core.mean, core.sd

    def design(self, d: pl.DataFrame):
        """(Z, offset, group of each column). Groups: 'g' global, 'l' linear time, 's' spline, 'c' category, 'i' category by
        time, 'r' category band, 'f' features, 'b' per-bin (S0)."""
        x = F.lg(d['p'].to_numpy().astype(float))
        u = d['u'].to_numpy().astype(float)
        cols, groups = [], []

        def add(group, *arrays):
            cols.extend(arrays)
            groups.extend([group] * len(arrays))

        if self.name == 'S0':
            b = bin_index(u)
            for i in range(len(BINS)):
                add('b', (b == i).astype(float), (b == i) * x)
            return np.column_stack(cols), x, groups
        L = scaled_log_hours(u)
        add('g', np.ones_like(x), x)
        add('l', L, L * x)
        if self.name != 'CT-A':
            for n in spline_terms(u).T:
                add('s', n, n * x)
        if self.name in ('CT-C', 'CT-D'):
            add('c', band(x, BANDS[0]), band(x, BANDS[1]))
            cat = d['category'].to_numpy()
            for name in CATEGORIES:
                one = (cat == name).astype(float)
                add('c', one, one * x)
                add('i', one * L, one * L * x)
                add('r', one * band(x, BANDS[0]))
        if self.anti:
            A = np.nan_to_num(np.clip(EM.EM2._matrix(d, self.anti) / self.rms, -EM.Z_CLIP, EM.Z_CLIP), nan=0.0)
            S = np.nan_to_num(np.clip((EM.EM2._matrix(d, self.sym) - self.mean) / self.sd, -EM.Z_CLIP, EM.Z_CLIP), nan=0.0)
            add('f', *A.T, *(S * x[:, None]).T)
        return np.column_stack(cols), x, groups

    def penalty(self, groups: list, lam_s: float, lam_c: float, lam_f: float) -> np.ndarray:
        value = {'g': 1.0, 'l': 10.0, 's': lam_s, 'c': lam_c, 'i': 3 * lam_c, 'r': 300.0, 'f': lam_f, 'b': 10.0}
        return np.array([value[g] for g in groups])

    def grid(self) -> list:
        spline = EM.STRUCTURE_GRID if self.name in ('CT-B', 'CT-C', 'CT-D') else (100.0,)
        cats = EM.STRUCTURE_GRID if self.name in ('CT-C', 'CT-D') else (100.0,)
        if self.name == 'CT-D':                      # spline and category penalties share one value, to keep the search small
            return [(s, s, f) for s in spline for f in EM.FEATURE_GRID]
        return [(s, c, 100.0) for s in spline for c in cats]

    # -- fit -----------------------------------------------------------------------------------------------------------------
    def select(self, d: pl.DataFrame, w: np.ndarray):
        """Penalties by 5-fold cross-validation grouped by event family, inside the training rows."""
        grid = self.grid()
        if len(grid) == 1:
            self.lam_s, self.lam_c, self.lam_f = grid[0]
            return self
        y = d['y'].to_numpy()
        folds = np.array([EM.fold_of(f) for f in d['family'].to_list()])
        loss = np.zeros(len(grid))
        for k in range(5):
            tr, te = folds != k, folds == k
            if not te.any() or tr.sum() < 100:
                continue
            m = Horizon(self.name)
            dtr, dte = d.filter(pl.Series(tr)), d.filter(pl.Series(te))
            m._scaler(dtr)
            Ztr, otr, groups = m.design(dtr)
            Zte, ote, _ = m.design(dte)
            beta = None
            for g, lams in enumerate(grid):
                beta = EM.newton(Ztr, otr, y[tr], w[tr], m.penalty(groups, *lams), beta, tol=1e-6)
                p = np.clip(EM.sigmoid(ote + Zte @ beta), *CLIP)
                loss[g] -= float(np.sum(w[te] * (y[te] * np.log(p) + (1 - y[te]) * np.log(1 - p))))
        self.lam_s, self.lam_c, self.lam_f = grid[int(np.argmin(loss))]
        return self

    def fit(self, d: pl.DataFrame, w: np.ndarray, select: bool = True):
        if select:
            self.select(d, w)
        self._scaler(d)
        Z, offset, groups = self.design(d)
        y = d['y'].to_numpy()
        lam = self.penalty(groups, self.lam_s, self.lam_c, self.lam_f)
        self.beta = EM.newton(Z, offset, y, w, lam)
        self.sigma = EM.sandwich(Z, offset, y, w, lam, self.beta, d['event_id'].to_numpy())
        return self

    def predict(self, d: pl.DataFrame, cells: dict | None = None):
        """(probability, standard error). Outside the supported cells: the market price, standard error NaN (no signal)."""
        Z, offset, _ = self.design(d)
        p = np.clip(EM.sigmoid(offset + Z @ self.beta), *CLIP)
        se = p * (1 - p) * np.sqrt(np.maximum(np.einsum('ij,jk,ik->i', Z, self.sigma, Z), 0.0))
        if cells is not None:
            ok = supported(d, cells)
            p = np.where(ok, p, np.clip(d['p'].to_numpy(), *CLIP))
            se = np.where(ok, se, np.nan)
        return p, se


def monotone_violations(model: Horizon, cells: dict) -> float:
    """Share of grid steps at which the prediction falls when the market price rises (features held at missing)."""
    prices = np.linspace(0.02, 0.98, 97)
    hours = np.exp(np.linspace(0.0, math.log(720.0), 25))
    cats = [c for c in CATEGORIES if cells.get(c)]
    frame = pl.DataFrame({'category': np.repeat(cats, len(hours) * len(prices)).tolist(),
                          'u': np.tile(np.repeat(hours, len(prices)), len(cats)),
                          'p': np.tile(prices, len(cats) * len(hours))})
    frame = frame.with_columns([pl.lit(np.nan).alias(n) for n in model.anti + model.sym])
    Z, offset, _ = model.design(frame)
    z = (offset + Z @ model.beta).reshape(len(cats), len(hours), len(prices))
    ok = supported(frame, cells).reshape(z.shape)
    steps = np.diff(z, axis=2)[ok[:, :, 1:]]
    return float((steps < 0).mean()) if steps.size else 0.0


class Challenger:
    """CT-E: EM2-MF-NL's fixed boosted trees on continuous time. Predictive only."""

    def _X(self, d: pl.DataFrame):
        x = F.lg(d['p'].to_numpy().astype(float))
        cat = np.array([CATEGORIES.index(c) for c in d['category'].to_list()], float)
        feats = EM.EM2._matrix(d, F.PRICE_ANTI + F.CROSS_ANTI + F.PRICE_SYM)
        return np.column_stack([x, np.log(d['u'].to_numpy()), cat, feats]), x

    def fit(self, d: pl.DataFrame, w: np.ndarray):
        import lightgbm as lgb
        X, x = self._X(d)
        data = lgb.Dataset(X, label=d['y'].to_numpy(), weight=w, init_score=x, categorical_feature=[2], free_raw_data=True)
        self.booster = lgb.train(EM.NL_PARAMS, data, num_boost_round=EM.NL_ROUNDS)
        return self

    def predict(self, d: pl.DataFrame, cells: dict | None = None):
        X, x = self._X(d)
        p = np.clip(EM.sigmoid(x + self.booster.predict(X, raw_score=True)), *CLIP)
        if cells is not None:
            p = np.where(supported(d, cells), p, np.clip(d['p'].to_numpy(), *CLIP))
        return p
