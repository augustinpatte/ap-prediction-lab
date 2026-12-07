"""Grouped, purged, expanding-window walk-forward. Every prediction is made by models fitted only on rows whose market had
closed (plus an embargo) before the block began, with the events of the block removed from training."""
from __future__ import annotations

import json
from datetime import datetime, timezone

import numpy as np
import polars as pl

from ..calibration import models as M
from ..calibration import tables as T
from ..entry_models.em1 import Bundle
from . import features as F
from . import model as EM
from .common import ROOT

BLOCK = 7 * 86400
FIRST_BLOCK = int(datetime(2025, 7, 1, tzinfo=timezone.utc).timestamp())
MIN_TRAIN_EVENTS = 200
RESELECT_EVERY = 4
FLOW_MIN_EVENTS = 100
CAL_CELLS = {'CAL60-30D': ('30d', 'B', 0.55, 0.65), 'CAL70-24H': ('24h', 'B', 0.65, 0.75), 'CAL70-6H': ('6h', 'B', 0.65, 0.75)}
CAL_MIN_EVENTS = 30
PERIODS = (('P1', '2025-07-01', '2026-01-01'), ('P2', '2026-01-01', '2026-07-01'), ('P3', '2026-07-01', '2026-09-29'))

ABLATIONS = {
    'without_momentum': ('mom_5m', 'mom_15m', 'mom_1h', 'mom_6h', 'mom_24h', 'mom_72h', 'mom_7d', 'accel_1h', 'accel_6h', 'vamom_24h', 'persist_24h'),
    'without_level_and_range': ('dev_mean_24h', 'dev_mean_7d', 'range_pos_7d'),
    'without_volatility_and_activity': ('vol_24h', 'jumps_24h', 'quiet_hours', 'activity_24h', 'no_24h_window'),
}


def period_of(t: np.ndarray) -> np.ndarray:
    out = np.full(len(t), '', dtype=object)
    for name, a, b in PERIODS:
        lo = datetime.fromisoformat(a).replace(tzinfo=timezone.utc).timestamp()
        hi = datetime.fromisoformat(b).replace(tzinfo=timezone.utc).timestamp()
        out[(t >= lo) & (t < hi)] = name
    return out


def variant_models() -> dict:
    out = {name: EM.EM2.variant(name) for name in EM.VARIANTS}
    anti, sym = EM.VARIANTS['EM2-MF-AX']
    for name, drop in ABLATIONS.items():
        out[name] = EM.EM2([a for a in anti if a not in drop], [s for s in sym if s not in drop], name)
    return out


def training_rows(pool: pl.DataFrame, block_start: int, block_events: list, embargo_days: int) -> pl.DataFrame:
    return pool.filter((pl.col('closed_ts') + embargo_days * 86400 < block_start) & ~pl.col('event_id').is_in(block_events))


def cal_predictions(train: pl.DataFrame, test: pl.DataFrame) -> dict:
    out = {}
    for name, (horizon, side, lo, hi) in CAL_CELLS.items():
        pred = np.full(test.height, np.nan)
        tr = train.filter(pl.col('horizon') == horizon)
        if tr.height:
            q = tr['p'].to_numpy() if side == 'A' else 1 - tr['p'].to_numpy()
            z = tr['y'].to_numpy() if side == 'A' else 1 - tr['y'].to_numpy()
            inside = T.region_mask(np.round(q, 9), lo, hi)
            if inside.any() and tr.filter(pl.Series(inside))['event_id'].n_unique() >= CAL_MIN_EVENTS:
                w = T.event_weights(tr.filter(pl.Series(inside)))
                freq = float(np.sum(w * z[inside]) / w.sum())
                qt = test['p'].to_numpy() if side == 'A' else 1 - test['p'].to_numpy()
                hit = (test['horizon'].to_numpy() == horizon) & T.region_mask(np.round(qt, 9), lo, hi)
                pred[hit] = freq if side == 'A' else 1 - freq
        out[name] = pred
    return out


def frozen_em1() -> Bundle:
    return Bundle.from_state(json.loads((ROOT / 'experiments/manifests/frozen_v3_candidates.json').read_text())['body']['entry_model'])


def bundle_predict(bundle: Bundle, test: pl.DataFrame) -> tuple[np.ndarray, np.ndarray]:
    ph, se = np.full(test.height, np.nan), np.full(test.height, np.nan)
    h = test['horizon'].to_numpy()
    for horizon, m in bundle.models.items():
        idx = np.flatnonzero(h == horizon)
        if not idx.size:
            continue
        sub = test[idx.tolist()]
        ok = m.in_range(sub)
        a, b = m.predict(sub)
        ph[idx[ok]], se[idx[ok]] = a[ok], b[ok]
    return ph, se


def run(pool: pl.DataFrame, *, embargo_days: int = 2, full: bool = True, progress=print) -> tuple[pl.DataFrame, dict]:
    """pool: labelled feature rows, sports included (EM1 and C5 are refitted exactly as registered, with them).
    full=False runs only the three registered variants (embargo sensitivity)."""
    non_sport = pool.filter(~pl.col('is_sport'))
    models = variant_models() if full else {n: EM.EM2.variant(n) for n in EM.VARIANTS}
    frozen = frozen_em1()
    parts, info = [], {'blocks': [], 'skipped_blocks_too_little_history': 0}
    start, last = FIRST_BLOCK, int(non_sport['t'].max())
    done = 0
    while start <= last:
        test = non_sport.filter((pl.col('t') >= start) & (pl.col('t') < start + BLOCK))
        if not test.height:
            start += BLOCK
            continue
        events = test['event_id'].unique().to_list()
        train_all = training_rows(pool, start, events, embargo_days)
        train = train_all.filter(~pl.col('is_sport'))
        if train['event_id'].n_unique() < MIN_TRAIN_EVENTS:
            info['skipped_blocks_too_little_history'] += 1
            start += BLOCK
            continue
        w = T.event_weights(train)
        cols = {}
        reselect = done % RESELECT_EVERY == 0
        for name, m in models.items():
            m.fit(train, w, select=reselect)
            cols[f'p:{name}'], cols[f'se:{name}'] = m.predict(test)
        if full:
            cols['p:EM2-MF-NL'] = EM.Nonlinear().fit(train, w).predict(test)
            wf = Bundle(False).fit(train_all, T.event_weights)
            cols['p:EM1-WF'], cols['se:EM1-WF'] = bundle_predict(wf, test)
            cols['p:EM1-FROZEN'], cols['se:EM1-FROZEN'] = bundle_predict(frozen, test)
            one = train_all.filter(pl.col('horizon') == '1h')
            is1h = test['horizon'].to_numpy() == '1h'
            for name, kind in (('C5-LOGISTIC', 'logistic'), ('C5-HIER', 'hierarchical')):
                pred = np.full(test.height, np.nan)
                if one.height >= 100 and is1h.any():
                    fitted = M.MODELS[kind]().fit(one, T.event_weights(one))
                    pred[is1h] = fitted.predict(test)[is1h]
                cols[f'p:{name}'] = pred
            for name, pred in cal_predictions(train_all, test).items():
                cols[f'p:{name}'] = pred
        parts.append(test.with_columns([pl.Series(k, v, dtype=pl.Float64) for k, v in cols.items()]).with_columns(pl.lit(start).alias('block_start')))
        info['blocks'].append({'start': start, 'test_rows': test.height, 'train_rows': train.height, 'train_events': train['event_id'].n_unique(),
                               'latest_training_close_plus_embargo': int(train['closed_ts'].max()) + embargo_days * 86400,
                               'penalties': {n: [m.lam_s, m.lam_f] for n, m in models.items() if n.startswith('EM2')}})
        done += 1
        if done % 10 == 0:
            progress(f'embargo {embargo_days}d: {done} blocks, training rows {train.height}')
        start += BLOCK
    pred = pl.concat(parts, how='diagonal_relaxed')
    pred = pred.with_columns(pl.Series('period', period_of(pred['t'].to_numpy()).tolist(), dtype=pl.Utf8))
    if full:
        pred, info['flow'] = flow_pass(pred, embargo_days)
    return pred, info


def flow_pass(pred: pl.DataFrame, embargo_days: int) -> tuple[pl.DataFrame, dict]:
    """EM2-MF-AF on trade-tape rows. Its training rows are earlier blocks, so their EM2-MF-A probability is out of sample."""
    tape = pred.filter(pl.col('has_tape') == 1.0).with_columns(pl.col('p:EM2-MF-A').alias('p_base'))
    out = np.full(tape.height, np.nan)
    starts = tape['block_start'].to_numpy()
    fitted = 0
    for start in np.unique(starts):
        idx = np.flatnonzero(starts == start)
        test = tape[idx.tolist()]
        train = tape.filter((pl.col('closed_ts') + embargo_days * 86400 < int(start)) & ~pl.col('event_id').is_in(test['event_id'].unique().to_list()))
        if not train.height or train['event_id'].n_unique() < FLOW_MIN_EVENTS:
            continue
        out[idx] = EM.FlowCorrection().fit(train, T.event_weights(train)).predict(test)
        fitted += 1
    add = tape.select('cid', 'horizon').with_columns(pl.Series('p:EM2-MF-AF', out, dtype=pl.Float64))
    pred = pred.join(add, on=['cid', 'horizon'], how='left', maintain_order='left')
    return pred, {'tape_rows': tape.height, 'tape_events': tape['event_id'].n_unique(), 'blocks_fitted': fitted,
                  'rows_predicted': int(np.isfinite(out).sum())}
