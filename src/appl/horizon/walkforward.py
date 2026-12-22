"""Chronological walk-forward. Every prediction comes from models fitted only on rows whose market had closed, plus an
embargo, before its 7-day block began, with the block's events removed. Sensitivities are the registered three."""
from __future__ import annotations

import json
import time

import numpy as np
import polars as pl

from ..calibration import tables as T
from ..calibration.observations import HORIZONS
from ..config import Config
from ..em2 import data as D
from ..em2 import walkforward as W2
from ..vike_research import culture_model
from . import OUT, STATE
from . import data as H
from . import model as M

VARIANTS = {'base': {'embargo_days': 2, 'family_excluded': False, 'lag': 0},
            'embargo_7d': {'embargo_days': 7, 'family_excluded': False, 'lag': 0},
            'family_excluded': {'embargo_days': 2, 'family_excluded': True, 'lag': 0},
            'lagged_price': {'embargo_days': 2, 'family_excluded': False, 'lag': 1}}
EXACT_COMPARATORS = ('EM1-WF', 'EM1-FROZEN', 'EM2-MF-0', 'EM2-MF-AX')


def support_cells() -> dict:
    return json.loads((OUT / 'dataset_feasibility.json').read_text())['coverage']['supported_cells']


def training_rows(pool: pl.DataFrame, start: int, events: list, families: list, embargo_days: int) -> pl.DataFrame:
    """Rows usable for a block that begins at `start`: outcome available before it, no event (or family) of the block."""
    keep = (pl.col('closed_ts') + embargo_days * 86400 < start) & ~pl.col('event_id').is_in(events)
    if families:
        keep = keep & ~pl.col('family').is_in(families)
    return pool.filter(keep)


def exact_rows(cfg: Config, families: dict) -> pl.DataFrame:
    """The seven registered horizons, as EM2 built them, for the comparison with the existing models."""
    full = pl.read_parquet(cfg.path('data', 'em2', 'features.parquet'))
    full = D.labelled(cfg, full)
    u = np.array([HORIZONS[h] / 3600 for h in full['horizon'].to_list()])
    return full.with_columns(pl.Series('u', u), pl.col('event_id').replace_strict(families, default=None).alias('family'))


def walk(cont: pl.DataFrame, exact: pl.DataFrame | None, cells: dict, *, embargo_days: int, family_excluded: bool,
         challenger: bool, progress=print) -> tuple[pl.DataFrame, pl.DataFrame | None, dict]:
    names = M.CANDIDATES + ('S0',)
    models = {n: M.Horizon(n) for n in names}
    parts_c, parts_e, info = [], [], {'blocks': [], 'skipped_too_little_history': 0}
    start, last, done = W2.FIRST_BLOCK, int(cont['t'].max()), 0
    while start <= last:
        inside = (pl.col('t') >= start) & (pl.col('t') < start + W2.BLOCK)
        test = cont.filter(inside)
        test_e = None if exact is None else exact.filter(inside & ~pl.col('is_sport'))
        if not test.height:
            start += W2.BLOCK
            continue
        events = test['event_id'].unique().to_list() + ([] if test_e is None else test_e['event_id'].unique().to_list())
        families = test['family'].unique().to_list() if family_excluded else []
        train = training_rows(cont, start, events, families, embargo_days)
        if train['event_id'].n_unique() < W2.MIN_TRAIN_EVENTS:
            info['skipped_too_little_history'] += 1
            start += W2.BLOCK
            continue
        w = T.event_weights(train)
        cols, cols_e, mono, penalties = {}, {}, {}, {}
        for name, m in models.items():
            m.fit(train, w, select=done % W2.RESELECT_EVERY == 0)
            cols[f'p:{name}'], cols[f'se:{name}'] = m.predict(test, cells)
            if test_e is not None and test_e.height:
                cols_e[f'p:{name}'], cols_e[f'se:{name}'] = m.predict(test_e, cells)
            if name != 'S0':
                mono[name] = M.monotone_violations(m, cells)
                penalties[name] = [m.lam_s, m.lam_c, m.lam_f]
        if challenger:
            e = M.Challenger().fit(train, w)
            cols['p:CT-E'] = e.predict(test, cells)
            if test_e is not None and test_e.height:
                cols_e['p:CT-E'] = e.predict(test_e, cells)
        if test_e is not None and test_e.height:
            # C1 refitted walk-forward on the pop-culture rows of the two horizons it was registered for
            past = training_rows(exact.filter((pl.col('domain') == 'pop-culture') & pl.col('horizon').is_in(list(culture_model.HORIZONS))),
                                 start, events, [], embargo_days)
            ph, se = np.full(test_e.height, np.nan), np.full(test_e.height, np.nan)
            where = ((test_e['domain'] == 'pop-culture') & test_e['horizon'].is_in(list(culture_model.HORIZONS))).to_numpy()
            if past['event_id'].n_unique() >= 30 and where.any():
                fitted = culture_model.fit(past)
                ph[where], se[where] = culture_model.predict(fitted, test_e['p'].to_numpy()[where])
            cols_e['p:C1-WF'], cols_e['se:C1-WF'] = ph, se
            parts_e.append(test_e.with_columns([pl.Series(k, v, dtype=pl.Float64) for k, v in cols_e.items()]))
        parts_c.append(test.with_columns([pl.Series(k, v, dtype=pl.Float64) for k, v in cols.items()])
                       .with_columns(pl.lit(start).alias('block_start')))
        info['blocks'].append({'start': start, 'test_rows': test.height, 'train_rows': train.height,
                               'train_events': train['event_id'].n_unique(),
                               'latest_training_close_plus_embargo': int(train['closed_ts'].max()) + embargo_days * 86400,
                               'events_shared_with_training': int(len(set(events) & set(train['event_id'].to_list()))),
                               'monotone_violations': mono, 'penalties': penalties})
        done += 1
        if done % 10 == 0:
            progress(f'  {done} blocks, training rows {train.height}')
        start += W2.BLOCK

    def stack(parts):
        if not parts:
            return None
        out = pl.concat(parts, how='diagonal_relaxed')
        return out.with_columns(pl.Series('period', W2.period_of(out['t'].to_numpy()).tolist(), dtype=pl.Utf8))
    return stack(parts_c), stack(parts_e), info


def run(cfg: Config, progress=print) -> dict:
    STATE.mkdir(parents=True, exist_ok=True)
    cells = support_cells()
    families = {r['event_id']: r['family'] for r in H.markets(cfg).select('event_id', 'family').unique('event_id').iter_rows(named=True)}
    cont = D.labelled(cfg, pl.read_parquet(STATE / 'observations.parquet'))
    exact = exact_rows(cfg, families)
    exact = exact.with_columns(pl.col('family').fill_null('unknown'))
    out = {}
    for name, v in VARIANTS.items():
        started = time.time()
        rows = cont
        if v['lag']:
            rows = D.labelled(cfg, H.build(cfg, lag_steps=v['lag'], progress=lambda *_: None)[0])
        base = name == 'base'
        pred, pred_e, info = walk(rows, exact if base else None, cells, embargo_days=v['embargo_days'],
                                  family_excluded=v['family_excluded'], challenger=base, progress=progress)
        pred.write_parquet(STATE / f'predictions_{name}.parquet')
        if base:
            other = pl.read_parquet(cfg.path('data', 'em2', 'predictions.parquet'))
            keep = [c for c in other.columns if c.split(':', 1)[-1] in EXACT_COMPARATORS and c.startswith(('p:', 'se:'))]
            pred_e = pred_e.join(other.select(['cid', 'horizon', 'dataset'] + keep), on=['cid', 'horizon', 'dataset'], how='left')
            pred_e.write_parquet(STATE / 'predictions_exact.parquet')
        (STATE / f'walkforward_{name}.json').write_text(json.dumps(info))
        out[name] = {'blocks': len(info['blocks']), 'rows': pred.height, 'seconds': round(time.time() - started)}
        progress(f'{name}: {out[name]}')
    return out
