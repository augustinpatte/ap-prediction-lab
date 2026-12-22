"""Dataset feasibility for continuous-horizon research. Reads prices, dates and categories; never an outcome column."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..calibration import observations as O
from ..config import Config
from ..em2 import data as D
from ..em2.common import SPORTS, clean, jdump
from ..priceset.build import processed_dir
from . import OUT, STATE
from . import data as H

PRICE_BANDS = (0.0, 0.02, 0.10, 0.25, 0.45, 0.55, 0.75, 0.90, 0.98, 1.0)
SUPPORT_MIN_EVENTS = 50


def pct(a, qs=(10, 50, 90)) -> dict:
    a = np.asarray(a, float)
    a = a[np.isfinite(a)]
    return {f'p{q}': float(np.percentile(a, q)) for q in qs} if a.size else {}


def timestamps(cfg: Config) -> dict:
    out = {}
    for dataset in D.DATASETS:
        mk = pl.read_parquet(processed_dir(cfg, dataset) / 'markets.parquet', columns=['cid', 'closed_ts', 'end_ts'])
        for kind, name in D.SERIES_FILES:
            s = pl.read_parquet(processed_dir(cfg, dataset) / f'{name}.parquet').filter(pl.col('t') < D.HOLDOUT_FLOOR_TS).sort(['cid', 't'])
            step = O.STEP[kind]
            gap = s.with_columns(g=pl.col('t').diff().over('cid'))['g'].drop_nulls().to_numpy() / step
            off = s['t'].to_numpy() % step
            joined = s.join(mk, on='cid', how='inner')
            out[f'{dataset}|{name}'] = {
                'points': s.height, 'markets': s['cid'].n_unique(), 'duplicates': s.height - s.unique(['cid', 't']).height,
                'share_within_60s_of_grid': float(((off <= 60) | (off >= step - 60)).mean()),
                'share_of_gaps_over_1.5_steps': float((gap > 1.5).mean()),
                'share_of_points_after_close': float((joined['t'] > joined['closed_ts']).mean())}
    return out


def schedule(mk: pl.DataFrame) -> dict:
    lag = (mk['closed_ts'] - mk['end_ts']).to_numpy() / 86400
    return {'closed_minus_scheduled_end_days': pct(lag, (1, 10, 25, 50, 75, 90, 99)),
            'share_closed_more_than_1d_early': float((lag < -1).mean()),
            'share_closed_within_60s_of_scheduled_end': float((np.abs(lag) * 86400 <= 60).mean()),
            'share_closed_more_than_2d_late': float((lag > 2).mean())}


def quotes(cfg: Config) -> dict:
    """Is there any historical bid and ask? Dataset B has columns named pre_bid and pre_ask: check what they are."""
    tr = pl.read_parquet(cfg.path('data', 'processed', 'walletset', 'orders_polymarket.parquet'), columns=['t_ms', 'pre_bid', 'pre_ask'])
    tr = tr.filter((pl.col('t_ms') < D.HOLDOUT_FLOOR_TS * 1000) & pl.col('pre_bid').is_not_null() & pl.col('pre_ask').is_not_null())
    return {'dataset_b_rows_with_pre_bid_and_ask': tr.height,
            'share_where_bid_equals_ask': float((tr['pre_bid'] == tr['pre_ask']).mean()),
            'conclusion': 'they are the previous trade price, not a quote: no historical bid, ask or depth exists for any development market'}


def coverage(frame: pl.DataFrame) -> dict:
    cats = sorted(frame['category'].unique().to_list())
    cell = lambda f: {'observations': f.height, 'markets': f['cid'].n_unique(), 'events': f['event_id'].n_unique()}
    matrix = {c: {b: cell(frame.filter((pl.col('category') == c) & (pl.col('horizon') == b))) for b in H.BINS} for c in cats}
    band = np.clip(np.searchsorted(PRICE_BANDS, frame['p'].to_numpy(), side='right') - 1, 0, len(PRICE_BANDS) - 2)
    bands = {}
    for i, (lo, hi) in enumerate(zip(PRICE_BANDS[:-1], PRICE_BANDS[1:])):
        f = frame.filter(pl.Series(band == i))
        bands[f'{lo:.2f}-{hi:.2f}'] = {b: f.filter(pl.col('horizon') == b)['event_id'].n_unique() for b in H.BINS} | {'all': cell(f)}
    return {'by_bin': {b: cell(frame.filter(pl.col('horizon') == b)) for b in H.BINS}, 'by_category_and_bin': matrix,
            'by_price_band': bands,
            'supported_cells': {c: [b for b in H.BINS if matrix[c][b]['events'] >= SUPPORT_MIN_EVENTS] for c in cats}}


def dependence(mk: pl.DataFrame, frame: pl.DataFrame) -> dict:
    per_event = mk.group_by('event_id').len()['len']
    per_family = mk.select('family', 'event_id').unique().group_by('family').len().sort('len', descending=True)['len']
    days = mk.with_columns(day=pl.col('end_ts') // 86400).select('day', 'event_id').unique().group_by('day').len()['len']
    obs_event = frame.group_by('event_id').len()['len']
    return {'markets_per_event': pct(per_event, (50, 90, 99)), 'events_per_family': pct(per_family, (50, 90, 99)),
            'largest_family_events': int(per_family.max()), 'share_of_events_in_families_of_10_or_more':
                float(per_family.filter(per_family >= 10).sum() / per_family.sum()),
            'events_per_scheduled_end_day': pct(days, (50, 90, 99)), 'observations_per_event': pct(obs_event, (10, 50, 90, 99)),
            'share_of_markets_in_neg_risk_events': float(mk['neg_risk'].mean()),
            'share_of_markets_in_partially_sampled_events': float(mk['partial'].mean())}


def run(cfg: Config, progress=print) -> dict:
    frame, counts = H.build(cfg, progress=progress)
    STATE.mkdir(parents=True, exist_ok=True)
    frame.write_parquet(STATE / 'observations.parquet')
    mk = H.markets(cfg)
    lo = np.maximum(mk['start_ts'].to_numpy() + H.MIN_AGE_S, mk['end_ts'].to_numpy() - 720 * 3600)
    hi = np.minimum(mk['closed_ts'].to_numpy(), mk['end_ts'].to_numpy() - 3600)
    hours = np.maximum(hi - lo, 0) / 3600
    stale = frame.filter(pl.col('quiet_hours').is_finite())['quiet_hours'].to_numpy()
    avail = pl.read_parquet(processed_dir(cfg) / 'outcome_availability.parquet')
    out = {
        'id': 'CONTINUOUS-3 dataset feasibility', 'outcomes_read': False,
        'markets': mk.height, 'events': mk['event_id'].n_unique(), 'families': mk['family'].n_unique(),
        'by_dataset': {r['dataset']: r['len'] for r in mk.group_by('dataset').len().to_dicts()},
        'live_market_hours_between_1h_and_30d': float(hours.sum()),
        'markets_with_any_such_hour': int((hours > 0).sum()),
        'drawn_observations': frame.height, 'observation_events': frame['event_id'].n_unique(),
        'observation_exclusions': counts['excluded'],
        'price_grid_used': {r['price_kind']: r['len'] for r in frame.group_by('price_kind').len().to_dicts()},
        'age_of_grid_value_s': pct(frame['age_s'], (50, 90, 99)),
        'hours_since_price_last_changed': pct(np.expm1(stale), (25, 50, 75, 90)), 'hours_since_change_cap': 168,
        'timestamps': timestamps(cfg), 'schedule': schedule(mk), 'quotes': quotes(cfg),
        'fees': {'markets_with_fees_enabled': int(mk['fees_enabled'].sum()), 'share': float(mk['fees_enabled'].mean())},
        'verified_resolution_times': {'checked': avail.height, 'verified': int(avail['outcome_known_ts'].is_not_null().sum())},
        'coverage': coverage(frame), 'dependence': dependence(mk, frame), 'support_min_events': SUPPORT_MIN_EVENTS}
    jdump(OUT / 'dataset_feasibility.json', clean(out))
    return out
