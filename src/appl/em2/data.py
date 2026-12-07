"""The admissible training and development pool, with its features. Outcomes join only in `labelled()`.

Sources: dataset A2 (events ending 2025, consumed once in V3) and dataset A (V2 development and validation). Both are
EXPLORATORY here. The sealed V2 final period is never opened: nothing is read from data/protected/priceset, every market whose
scheduled end is on or after 2026-09-29 is dropped (the owner's two-day margin), and every price or trade stamped on or after
that day is discarded at load.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..config import Config
from ..priceset.build import processed_dir
from . import features as F
from .common import STATE, SPORTS

HOLDOUT_FLOOR_TS = 1790640000      # 2026-09-29T00:00Z: 2026-10-01 minus the owner-set 2 day margin
SHORT_CRYPTO_MAX_LIFE = 8 * 86400
DATASETS = ('priceset_a2', 'priceset')
SERIES_FILES = (('m', 'series_five'), ('h', 'series_hourly'), ('d', 'series_daily'))
DOMAINS = ('crypto_long', 'crypto_short', 'economy', 'finance', 'geopolitics', 'politics', 'pop-culture', 'tech', 'weather')


def domain_of(category: str, start_ts, end_ts) -> str:
    """Category, with crypto split by scheduled lifetime (both known when the market opens)."""
    if category != 'crypto':
        return category
    return 'crypto_short' if start_ts is not None and end_ts - start_ts <= SHORT_CRYPTO_MAX_LIFE else 'crypto_long'


class SeriesStore:
    """Per-market grids, cut at the holdout floor when loaded."""

    def __init__(self, cfg: Config, dataset: str, cut: int = HOLDOUT_FLOOR_TS):
        d = processed_dir(cfg, dataset)
        self.parts = {}
        for kind, name in SERIES_FILES:
            frame = pl.read_parquet(d / f'{name}.parquet').filter(pl.col('t') < cut).sort(['cid', 't'])
            self.parts[kind] = {k[0]: (v['t'].to_numpy(), v['p'].to_numpy()) for k, v in frame.partition_by('cid', as_dict=True).items()}

    def get(self, cid: str) -> dict:
        return {kind: part.get(cid) for kind, part in self.parts.items()}


def admissible(cfg: Config) -> tuple[pl.DataFrame, dict]:
    """Observations of the calibration subset from both datasets, no outcome, with the exclusions counted."""
    frames, counts, seen_events = [], {}, set()
    for dataset in reversed(DATASETS):          # dataset A first: an event listed in both stays with A
        d = processed_dir(cfg, dataset)
        obs = pl.read_parquet(d / 'observations.parquet').filter(pl.col('calib'))
        mk = pl.read_parquet(d / 'markets.parquet').select('cid', 'start_ts', 'end_ts', 'closed_ts')
        ev = pl.read_parquet(d / 'events.parquet').select('event_id', 'neg_risk', 'partial', 'n_markets_listed')
        obs = obs.join(mk, on='cid', how='left').join(ev, on='event_id', how='left')
        n0 = obs.height
        obs = obs.filter((pl.col('end_ts') < HOLDOUT_FLOOR_TS) & (pl.col('t') < HOLDOUT_FLOOR_TS))
        n1 = obs.height
        obs = obs.filter(~pl.col('event_id').is_in(list(seen_events)))
        counts[dataset] = {'calibration_subset_rows': n0, 'dropped_end_within_holdout_margin': n0 - n1,
                           'dropped_event_also_in_other_dataset': n1 - obs.height, 'kept_rows': obs.height}
        seen_events |= set(obs['event_id'].unique().to_list())
        frames.append(obs.with_columns(pl.lit(dataset).alias('dataset')))
    pool = pl.concat(frames, how='diagonal_relaxed')
    domains = [domain_of(c, s, e) for c, s, e in zip(pool['category'], pool['start_ts'], pool['end_ts'])]
    pool = pool.with_columns(pl.Series('domain', domains), pl.col('category').is_in(list(SPORTS)).alias('is_sport'))
    return pool.sort(['t', 'cid', 'horizon']), counts


def _siblings(cfg: Config, dataset: str, store: SeriesStore) -> dict:
    """{event_id: {cid: {...}}} for complete (not sampled down) neg-risk events only."""
    d = processed_dir(cfg, dataset)
    ev = pl.read_parquet(d / 'events.parquet').filter(pl.col('neg_risk') & ~pl.col('partial'))
    keep = set(ev['event_id'].to_list())
    out = {}
    mk = pl.read_parquet(d / 'markets.parquet').select('cid', 'event_id', 'start_ts', 'closed_ts')
    for r in mk.iter_rows(named=True):
        if r['event_id'] in keep:
            s = store.get(r['cid'])['d']
            out.setdefault(r['event_id'], {})[r['cid']] = {'daily': s if s is not None else (np.array([], int), np.array([])),
                                                           'start_ts': r['start_ts'], 'closed_ts': r['closed_ts']}
    return out


def trade_tape(cfg: Config) -> dict:
    """{cid: {'t','side','notional'}} from dataset B. Participant columns are deliberately never read."""
    d = cfg.path('data', 'processed', 'walletset')
    mk = pl.read_parquet(d / 'markets.parquet', columns=['market_id', 'condition_id'])
    tr = pl.read_parquet(d / 'orders_polymarket.parquet', columns=['market_id', 't_ms', 'side', 'notional'])
    tr = tr.filter(pl.col('t_ms') < HOLDOUT_FLOOR_TS * 1000).join(mk, on='market_id', how='inner').sort(['condition_id', 't_ms'])
    return {k[0].lower(): {'t': v['t_ms'].to_numpy() / 1000.0, 'side': v['side'].to_numpy().astype(float), 'notional': v['notional'].to_numpy()}
            for k, v in tr.partition_by('condition_id', as_dict=True).items()}


def build(cfg: Config, progress=print) -> tuple[pl.DataFrame, dict]:
    """Observations plus every EM2-MF feature (NaN where unavailable). No outcome is read."""
    pool, counts = admissible(cfg)
    trades = trade_tape(cfg)
    parts = []
    for dataset in DATASETS:
        sub = pool.filter(pl.col('dataset') == dataset)
        store = SeriesStore(cfg, dataset)
        groups = _siblings(cfg, dataset, store)
        rows = []
        cache = {}
        for r in sub.iter_rows(named=True):
            feat = {}
            if not r['is_sport']:
                s = cache.get(r['cid'])
                if s is None:
                    s = cache[r['cid']] = store.get(r['cid'])
                feat.update(F.price_features(s, r['t']))
                g = groups.get(r['event_id'])
                if g and r['cid'] in g:
                    feat.update(F.cross_features(r['cid'], g, r['t']))
                tape = trades.get(r['cid'].lower())
                if tape is not None:
                    feat.update(F.flow_features(tape, r['t']))
                    feat['has_tape'] = 1.0
            rows.append(feat)
        names = F.PRICE_ANTI + F.PRICE_SYM + F.CROSS_ANTI + F.FLOW_ANTI + F.FLOW_SYM + ('_group_sum', '_group_size', 'has_tape')
        cols = [pl.Series(n, [float(x.get(n, np.nan)) for x in rows], dtype=pl.Float64) for n in names]
        parts.append(sub.with_columns(cols))
        progress(f'features: {dataset} {sub.height} rows')
    full = pl.concat(parts, how='diagonal_relaxed').sort(['t', 'cid', 'horizon'])
    STATE.mkdir(parents=True, exist_ok=True)
    full.write_parquet(STATE / 'features.parquet')
    return full, counts


def coverage(full: pl.DataFrame) -> dict:
    """Share of non-sports rows on which each feature exists, overall and by horizon. Outcome-blind."""
    d = full.filter(~pl.col('is_sport'))
    names = F.PRICE_ANTI + F.PRICE_SYM + F.CROSS_ANTI + F.FLOW_ANTI + F.FLOW_SYM
    horizons = sorted(d['horizon'].unique().to_list())
    out = {}
    for n in names:
        ok = ~np.isnan(d[n].to_numpy())
        h = d['horizon'].to_numpy()
        out[n] = {'share': float(ok.mean()), 'rows': int(ok.sum()),
                  'by_horizon': {x: float(ok[h == x].mean()) for x in horizons}}
    return out


def labelled(cfg: Config, full: pl.DataFrame) -> pl.DataFrame:
    """Join the settled outcome (y = 1 when the first outcome won). Rows without a binary settlement are dropped."""
    from ..v3.a2_gate import read_outcomes_exploratory
    from ..validation import cal_outcomes
    a = cal_outcomes.load(cfg).select('cid', 'y_first').with_columns(pl.lit('priceset').alias('dataset'))
    b = read_outcomes_exploratory(cfg, 'EXPLORATORY DEVELOPMENT of EM2-MF (owner brief 2026-12-07); never independent evidence')
    b = b.select('cid', 'y_first').with_columns(pl.lit('priceset_a2').alias('dataset'))
    y = pl.concat([a, b], how='vertical_relaxed')
    j = full.join(y, on=['cid', 'dataset'], how='left')
    return j.filter(pl.col('y_first').is_not_null() & pl.col('closed_ts').is_not_null()).with_columns(
        pl.col('y_first').cast(pl.Float64).alias('y')).sort(['t', 'cid', 'horizon'])
