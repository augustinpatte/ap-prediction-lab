"""WINDOW-TOLERANCE-1 (config/preregistration_window_tolerance.yaml). Offline, consumed development data, no request.

    PYTHONPATH=src python scripts/window_tolerance.py
"""
from __future__ import annotations

import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.calibration import observations as O  # noqa: E402
from appl.config import Config  # noqa: E402
from appl.em2 import data as D  # noqa: E402
from appl.em2 import model as EM  # noqa: E402
from appl.em2.common import SPORTS  # noqa: E402
from appl.em2.walkforward import frozen_em1  # noqa: E402
from appl.priceset.build import processed_dir  # noqa: E402
from appl.v3.a2_gate import read_outcomes_exploratory  # noqa: E402
from appl.validation import cal_outcomes  # noqa: E402
from appl.vike_research import culture_model  # noqa: E402

B, SEED, MARGIN, FRACTION = 2000, 20261222, 0.002, 1 / 12
MODELS = ('EM1', 'EM2-MF-0', 'C1')
OUT = ROOT / 'reports/continuous_1/window_tolerance.json'


def pairs(cfg: Config, dataset: str) -> pl.DataFrame:
    d = processed_dir(cfg, dataset)
    markets = pl.read_parquet(d / 'markets.parquet')
    markets = markets.filter(pl.col('calib') & ~pl.col('category').is_in(list(SPORTS)) & (pl.col('end_ts') < D.HOLDOUT_FLOOR_TS))
    raw = {k: pl.read_parquet(d / f'series_{n}.parquet').partition_by('cid', as_dict=True)
           for k, n in (('d', 'daily'), ('h', 'hourly'), ('m', 'five'))}
    at = dict(O.HORIZONS)
    late = {h: s * (1 - FRACTION) for h, s in O.HORIZONS.items()}
    rows = []
    for m in markets.iter_rows(named=True):
        series = {}
        for k in ('d', 'h', 'm'):
            part = raw[k].get((m['cid'],))
            series[k] = O.Series(part['t'].to_numpy(), part['p'].to_numpy()) if part is not None else None
        first = {r['horizon']: r for r in O.build_for_market(m, series, at)[0]}
        second = {r['horizon']: r for r in O.build_for_market(m, series, late)[0]}
        for horizon in first.keys() & second.keys():
            a, b = first[horizon], second[horizon]
            if b['t'] >= D.HOLDOUT_FLOOR_TS:
                continue
            rows.append({'cid': m['cid'], 'event_id': str(m['event_id']), 'category': m['category'], 'horizon': horizon,
                         'domain': D.domain_of(m['category'], m['start_ts'], m['end_ts']), 'p': a['p'], 'p_late': b['p']})
    return pl.DataFrame(rows, infer_schema_length=None).with_columns(pl.lit(dataset).alias('dataset'))


def predictions(d: pl.DataFrame, price: str) -> dict:
    """Model name -> probability (NaN where the frozen model does not apply)."""
    frame = d.select('horizon', 'category', 'domain', pl.col(price).alias('p'))
    out = {m: np.full(d.height, np.nan) for m in MODELS}
    horizon = frame['horizon'].to_numpy()
    for h, model in frozen_em1().models.items():
        i = np.flatnonzero(horizon == h)
        if i.size:
            part = frame[i.tolist()]
            ok = model.in_range(part)
            out['EM1'][i[ok]] = model.predict(part)[0][ok]
    state = json.loads((ROOT / 'experiments/manifests/em2_frozen.json').read_text())['models']['EM2-MF-0']
    ok = np.isin(frame['domain'].to_numpy(), D.DOMAINS)
    out['EM2-MF-0'][ok] = EM.EM2.from_state(state).predict(frame.filter(pl.Series(ok)))[0]
    culture = (frame['category'] == 'pop-culture').to_numpy() & np.isin(horizon, culture_model.HORIZONS)
    out['C1'][culture] = culture_model.predict(json.loads(culture_model.FROZEN.read_text()), frame['p'].to_numpy()[culture])[0]
    return out


def logloss(p, y):
    p = np.clip(p, 0.001, 0.999)
    return -(y * np.log(p) + (1 - y) * np.log(1 - p))


def interval(value: np.ndarray, weight: np.ndarray, event: np.ndarray) -> dict:
    _, idx = np.unique(event, return_inverse=True)
    n = idx.max() + 1
    num, den = np.bincount(idx, weight * value, n), np.bincount(idx, weight, n)
    rng = np.random.default_rng(SEED)
    draws = rng.integers(0, n, size=(B, n))
    boot = num[draws].sum(axis=1) / den[draws].sum(axis=1)
    lo, hi = np.percentile(boot, [2.5, 97.5])
    return {'mean': float(num.sum() / den.sum()), 'lo': float(lo), 'hi': float(hi), 'events': int(n), 'observations': int(value.size)}


def run(cfg: Config | None = None) -> dict:
    cfg = cfg or Config(ROOT)
    pool = pl.concat([pairs(cfg, name) for name in D.DATASETS], how='vertical_relaxed')
    y = pl.concat([cal_outcomes.load(cfg).select('cid', 'y_first').with_columns(pl.lit('priceset').alias('dataset')),
                   read_outcomes_exploratory(cfg, 'EXPLORATORY DEVELOPMENT: WINDOW-TOLERANCE-1, decision-time sensitivity of frozen models')
                   .select('cid', 'y_first').with_columns(pl.lit('priceset_a2').alias('dataset'))], how='vertical_relaxed')
    pool = pool.join(y, on=['cid', 'dataset'], how='inner').filter(pl.col('y_first').is_not_null())
    pool = pool.filter(pl.col('p').is_between(0.02, 0.98) & pl.col('p_late').is_between(0.02, 0.98))
    pool = pool.unique(['cid', 'horizon'], keep='first', maintain_order=True).sort(['cid', 'horizon'])
    weight = pool.select((1.0 / pl.len().over(['event_id', 'horizon'])).alias('w'))['w'].to_numpy()
    outcome = pool['y_first'].cast(pl.Float64).to_numpy()
    p, late = pool['p'].to_numpy(), pool['p_late'].to_numpy()
    at, inside = predictions(pool, 'p'), predictions(pool, 'p_late')
    out = {'id': 'WINDOW-TOLERANCE-1', 'run_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
           'registration_sha256': hashlib.sha256((ROOT / 'config/preregistration_window_tolerance.yaml').read_bytes()).hexdigest(),
           'margin_nats': MARGIN, 'window_fraction_of_horizon': FRACTION, 'pairs': pool.height, 'models': {}}
    events = pool['event_id'].to_numpy()
    for name in MODELS:
        ok = np.isfinite(at[name]) & np.isfinite(inside[name])
        gain_at = logloss(at[name], outcome) - logloss(p, outcome)
        gain_in = logloss(inside[name], outcome) - logloss(late, outcome)
        d = gain_in - gain_at
        pooled = interval(d[ok], weight[ok], events[ok])
        by = {}
        for h in sorted(set(pool['horizon'].to_list()), key=lambda h: O.HORIZONS[h]):
            m = ok & (pool['horizon'].to_numpy() == h)
            if m.sum() > 20:
                by[h] = interval(d[m], weight[m], events[m])
        out['models'][name] = {'pooled_D': pooled, 'model_minus_market_at_horizon': interval(gain_at[ok], weight[ok], events[ok]),
                               'model_minus_market_inside': interval(gain_in[ok], weight[ok], events[ok]),
                               'window_admitted': bool(pooled['hi'] <= MARGIN), 'by_horizon_descriptive': by}
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    with (ROOT / 'experiments/results/registry.jsonl').open('a') as f:
        f.write(json.dumps({'run': 'window_tolerance_1', 'utc': out['run_utc'],
                            'admitted': {m: v['window_admitted'] for m, v in out['models'].items()}}, sort_keys=True) + '\n')
    return out


if __name__ == '__main__':
    result = run()
    print(json.dumps({'pairs': result['pairs'],
                      'models': {m: {'D': v['pooled_D'], 'admitted': v['window_admitted']} for m, v in result['models'].items()}}, indent=1))
