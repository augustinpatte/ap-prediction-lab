"""Predictions of VIKE-EXP-1. W1 and C1 need no outcome of this sample; W2 and BOOK-1 are walk-forward on earlier resolutions."""
from __future__ import annotations

import json
from datetime import date, datetime, timezone

import numpy as np
import polars as pl

from ..em2 import model as EM
from ..em2.walkforward import frozen_em1
from . import ROOT, books, culture_model, weather

NAN = float('nan')
MAX_SPREAD = 0.10
W2_LAMBDA, W2_MIN_EVENTS, W2_CLIP = 10.0, 100, (0.005, 0.995)
M_MIN_EVENTS = 200
FAMILIES = {'book_shape': ('imb_top', 'imb_5', 'micro'), 'price_move': ('mom_10m',), 'trade_flow': ('flow_10m', 'trades_10m', 'max_trade_share'),
            'spread_and_depth': ('spread', 'rel_spread', 'log_depth5', 'depth_chg')}
FEATURE_GRID = (10.0, 30.0, 100.0, 300.0, 1000.0)


def lg(p):
    p = np.clip(np.asarray(p, float), 0.001, 0.999)
    return np.log(p / (1 - p))


def scored(frame: pl.DataFrame) -> pl.Series:
    return frame.select((pl.col('p').is_not_null() & (pl.col('ask') - pl.col('bid') <= MAX_SPREAD + 1e-9)).fill_null(False).alias('s'))['s']


def weights(frame: pl.DataFrame) -> np.ndarray:
    """1 / (markets of the same event at the same instant)."""
    return frame.select((1.0 / pl.len().over(['event_id', 't'])).alias('w'))['w'].to_numpy()


def column(frame: pl.DataFrame, name: str) -> np.ndarray:
    return frame[name].cast(pl.Float64).fill_null(NAN).to_numpy()


def add_weather(frame: pl.DataFrame, corrected: bool = False, failures: dict | None = None) -> tuple[pl.DataFrame, dict]:
    """W1 probability and standard error of every weather row. With `failures`, a station whose data cannot be obtained or read is
    recorded there and gets no W1 prediction instead of stopping the run (daily replay)."""
    data, dists = {}, {}
    ph, se, info = [], [], {'no_distribution': 0}
    for r in frame.iter_rows(named=True):
        if r['study'] != 'weather':
            ph.append(NAN)
            se.append(NAN)
            continue
        key = (r['station'], r['obs_date'])
        if key not in dists:
            if r['station'] not in data:
                try:
                    data[r['station']] = weather.station_data(r['station'], r['unit'], corrected)
                except Exception as exc:                          # W1 only: no other model reads this data
                    if failures is None:
                        raise
                    failures[r['station']] = exc
                    data[r['station']] = None
            dists[key] = None if data[r['station']] is None else \
                weather.predictive(*data[r['station']], date.fromisoformat(r['obs_date']), r['unit'])
        d = dists[key]
        if d is None:
            info['no_distribution'] += 1
            ph.append(NAN)
            se.append(NAN)
            continue
        p, s = weather.bracket_probability(d, r['lo'], r['hi'])
        ph.append(p)
        se.append(s)
    info['station_days'] = len(dists)
    return frame.with_columns(pl.Series('p:W1', ph, dtype=pl.Float64), pl.Series('se:W1', se, dtype=pl.Float64)), info


def add_fixed(frame: pl.DataFrame) -> pl.DataFrame:
    """CULT-CAL-1, frozen EM1, frozen EM2-MF-0 and the normalised market. No outcome involved."""
    p = column(frame, 'p')
    have = np.isfinite(p)
    c1, c1se = np.full(frame.height, NAN), np.full(frame.height, NAN)
    idx = have & (frame['study'] == 'culture').to_numpy()
    if idx.any():
        c1[idx], c1se[idx] = culture_model.predict(json.loads(culture_model.FROZEN.read_text()), p[idx])
    em1, em1se = np.full(frame.height, NAN), np.full(frame.height, NAN)
    em2, em2se = np.full(frame.height, NAN), np.full(frame.height, NAN)
    if have.any():
        sub = frame.filter(pl.Series(have)).select('horizon', 'category', 'domain', 'p')
        bundle = frozen_em1()
        a, b = np.full(sub.height, NAN), np.full(sub.height, NAN)
        h = sub['horizon'].to_numpy()
        for horizon, m in bundle.models.items():
            i = np.flatnonzero(h == horizon)
            if i.size:
                part = sub[i.tolist()]
                ok = m.in_range(part)
                x, y = m.predict(part)
                a[i[ok]], b[i[ok]] = x[ok], y[ok]
        em1[have], em1se[have] = a, b
        frozen = json.loads((ROOT / 'experiments/manifests/em2_frozen.json').read_text())['models']['EM2-MF-0']
        em2[have], em2se[have] = EM.EM2.from_state(frozen).predict(sub)
    frame = frame.with_columns([pl.Series(n, v, dtype=pl.Float64) for n, v in
                                (('p:C1', c1), ('se:C1', c1se), ('p:EM1', em1), ('se:EM1', em1se), ('p:EM2-MF-0', em2), ('se:EM2-MF-0', em2se))])
    norm = pl.when((pl.col('study') == 'weather') & pl.col('exhaustive') & (pl.col('p').count().over(['event_id', 't']) == pl.len().over(['event_id', 't']))) \
        .then(pl.col('p') / pl.col('p').sum().over(['event_id', 't'])).otherwise(None) if 'exhaustive' in frame.columns else pl.lit(None, dtype=pl.Float64)
    return frame.with_columns(norm.cast(pl.Float64).alias('p:B0n'))


def training(frame: pl.DataFrame, t: int) -> np.ndarray:
    """Rows usable to train a model that decides at t: an earlier decision whose market had resolved strictly before t."""
    return ((frame['t'] < t) & (frame['resolved_ts'] < t) & frame['y'].is_not_null()).fill_null(False).to_numpy()


def blend(frame: pl.DataFrame) -> tuple[pl.DataFrame, dict]:
    """W2, walk-forward by decision instant. `frame` holds scored weather rows with y and resolved_ts."""
    p, w1 = column(frame, 'p'), np.clip(column(frame, 'p:W1'), *W2_CLIP)
    offset = lg(p)
    Z = np.column_stack([np.ones(frame.height), lg(w1) - offset])
    y = column(frame, 'y')
    out, se = np.full(frame.height, NAN), np.full(frame.height, NAN)
    info = {'instants': []}
    events = frame['event_id'].to_numpy()
    observed_on = frame['obs_date'].to_numpy()
    for t in sorted(frame['t'].unique().to_list()):
        # registered: observation date at most the day before the decision date, AND resolved before the decision
        decision_day = datetime.fromtimestamp(t, timezone.utc).date().isoformat()
        train = training(frame, t) & np.isfinite(Z[:, 1]) & (observed_on < decision_day)
        test = (frame['t'] == t).to_numpy() & np.isfinite(Z[:, 1])
        n_events = len(set(events[train]))
        if n_events < W2_MIN_EVENTS or not test.any():
            continue
        lam = np.array([W2_LAMBDA, W2_LAMBDA])
        w = weights(frame.filter(pl.Series(train)))
        beta = EM.newton(Z[train], offset[train], y[train], w, lam)
        cov = EM.sandwich(Z[train], offset[train], y[train], w, lam, beta, events[train])
        out[test] = np.clip(EM.sigmoid(offset[test] + Z[test] @ beta), 0.001, 0.999)
        se[test] = out[test] * (1 - out[test]) * np.sqrt(np.maximum(np.einsum('ij,jk,ik->i', Z[test], cov, Z[test]), 0))
        info['instants'].append({'t': t, 'train_events': n_events, 'a': float(beta[0]), 'g': float(beta[1])})
    return frame.with_columns(pl.Series('p:W2', out, dtype=pl.Float64), pl.Series('se:W2', se, dtype=pl.Float64)), info


class BookModel:
    """logit(market) + a + b*x + odd features / rms + standardised even features * x, ridge toward the market."""

    def __init__(self, names=()):
        self.odd = tuple(n for n in books.ODD if n in names)
        self.even = tuple(n for n in books.EVEN if n in names)

    def _matrix(self, d, names):
        return np.column_stack([column(d, n) for n in names]) if names else np.zeros((d.height, 0))

    def _scale(self, d):
        A, S = self._matrix(d, self.odd), self._matrix(d, self.even)
        na = np.maximum(np.isfinite(A).sum(axis=0), 1)
        self.rms = np.sqrt(np.nansum(A ** 2, axis=0) / na)
        ns = np.maximum(np.isfinite(S).sum(axis=0), 1)
        self.mean = np.nansum(S, axis=0) / ns
        self.sd = np.sqrt(np.nansum((S - self.mean) ** 2, axis=0) / ns)
        self.rms, self.sd = np.where(self.rms > 1e-9, self.rms, 1.0), np.where(self.sd > 1e-9, self.sd, 1.0)

    def design(self, d):
        x = lg(column(d, 'p'))
        A = np.nan_to_num(np.clip(self._matrix(d, self.odd) / self.rms, -5, 5), nan=0.0, posinf=5.0, neginf=-5.0)
        S = np.nan_to_num(np.clip((self._matrix(d, self.even) - self.mean) / self.sd, -5, 5), nan=0.0) * x[:, None]
        return np.column_stack([np.ones_like(x), x, A, S]), x

    def _penalty(self, lam):
        return np.concatenate([[1.0, 1.0], np.full(len(self.odd) + len(self.even), lam)])

    def fit(self, d: pl.DataFrame) -> 'BookModel':
        y, w = column(d, 'y'), weights(d)
        folds = np.array([EM.fold_of(e) for e in d['event_id'].to_list()])
        grid = FEATURE_GRID if self.odd or self.even else FEATURE_GRID[:1]
        loss = np.zeros(len(grid))
        for k in range(5):
            tr, te = folds != k, folds == k
            if not te.any() or tr.sum() < 100:
                continue
            self._scale(d.filter(pl.Series(tr)))
            Ztr, otr = self.design(d.filter(pl.Series(tr)))
            Zte, ote = self.design(d.filter(pl.Series(te)))
            for g, lam in enumerate(grid):
                beta = EM.newton(Ztr, otr, y[tr], w[tr], self._penalty(lam))
                p = np.clip(EM.sigmoid(ote + Zte @ beta), 0.001, 0.999)
                loss[g] -= float(np.sum(w[te] * (y[te] * np.log(p) + (1 - y[te]) * np.log(1 - p))))
        self.lam = grid[int(np.argmin(loss))]
        self._scale(d)
        Z, offset = self.design(d)
        self.beta = EM.newton(Z, offset, y, w, self._penalty(self.lam))
        grad = Z.T @ (w * (y - EM.sigmoid(offset + Z @ self.beta))) - self._penalty(self.lam) * self.beta
        self.converged = bool(np.max(np.abs(grad)) < 1e-5)
        self.cov = EM.sandwich(Z, offset, y, w, self._penalty(self.lam), self.beta, d['event_id'].to_numpy())
        return self

    def predict(self, d):
        Z, offset = self.design(d)
        p = np.clip(EM.sigmoid(offset + Z @ self.beta), 0.001, 0.999)
        return p, p * (1 - p) * np.sqrt(np.maximum(np.einsum('ij,jk,ik->i', Z, self.cov, Z), 0))


def book_variants() -> dict:
    every = books.ODD + books.EVEN
    out = {'M0': (), 'M1': every}
    for family, names in FAMILIES.items():
        out[f'M1_without_{family}'] = tuple(n for n in every if n not in names)
    return out


def book_walk_forward(frame: pl.DataFrame) -> tuple[pl.DataFrame, dict]:
    """BOOK-1 on scored rows with a verified book, walk-forward by decision instant."""
    variants = book_variants()
    out = {n: np.full(frame.height, NAN) for n in variants}
    se = {n: np.full(frame.height, NAN) for n in variants}
    info = {'instants': [], 'all_converged': True}
    events = frame['event_id'].to_numpy()
    has = column(frame.with_columns(pl.col('has_book').cast(pl.Float64)), 'has_book') > 0.5
    for t in sorted(frame['t'].unique().to_list()):
        train = training(frame, t) & has
        test = (frame['t'] == t).to_numpy() & has
        n_events = len(set(events[train]))
        if n_events < M_MIN_EVENTS or not test.any():
            continue
        d_train, d_test = frame.filter(pl.Series(train)), frame.filter(pl.Series(test))
        for name, names in variants.items():
            m = BookModel(names).fit(d_train)
            out[name][test], se[name][test] = m.predict(d_test)
            info['all_converged'] &= m.converged
        info['instants'].append({'t': t, 'train_events': n_events, 'train_rows': int(train.sum()), 'test_rows': int(test.sum())})
    return frame.with_columns([pl.Series(f'p:{n}', v, dtype=pl.Float64) for n, v in out.items()]
                              + [pl.Series(f'se:{n}', v, dtype=pl.Float64) for n, v in se.items()]), info
