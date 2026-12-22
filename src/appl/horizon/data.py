"""Decision instants at arbitrary times between 1 hour and 30 days before the SCHEDULED end. No outcome is read here.

For each non-sport market with hourly and five-minute history, and each of six bins equally spaced in log(hours to end), two
instants are drawn from a hash of (market, bin, draw): never from a price, a volume or an outcome. The price is the last grid
value at or before the instant under the same age limits as the training observations; nothing is interpolated.
"""
from __future__ import annotations

import hashlib
import math
import re

import numpy as np
import polars as pl

from ..calibration import observations as O
from ..config import Config
from ..em2 import data as D
from ..em2 import features as F
from ..em2.common import SPORTS
from ..priceset.build import processed_dir

SEED = 20261222
BIN_EDGES_H = (1.0, 3.0, 9.0, 27.0, 81.0, 243.0, 720.0)
BINS = tuple(f'{int(a)}-{int(b)}h' for a, b in zip(BIN_EDGES_H[:-1], BIN_EDGES_H[1:]))
DRAWS = 2
MIN_AGE_S = O.MIN_HISTORY
_MONTHS = ('january|february|march|april|may|june|july|august|september|october|november|december|'
           'jan|feb|mar|apr|jun|jul|aug|sept|sep|oct|nov|dec|monday|tuesday|wednesday|thursday|friday|saturday|sunday')


def family_of(title: str) -> str:
    """Recurring series share a family: the event title without numbers, months, weekdays and punctuation."""
    s = re.sub(rf'\b({_MONTHS})\b', ' ', str(title).lower())
    s = re.sub(r'\d+(st|nd|rd|th)?', ' ', s)
    return ' '.join(re.sub(r'[^a-z ]+', ' ', s).split()) or 'untitled'


def draw_hours(cid: str, bin_index: int, k: int, seed: int = SEED) -> float:
    """Hours to the scheduled end, uniform in log inside the bin."""
    u = int(hashlib.sha256(f'{seed}:{cid}:{bin_index}:{k}'.encode()).hexdigest()[:13], 16) / 16 ** 13
    lo, hi = math.log(BIN_EDGES_H[bin_index]), math.log(BIN_EDGES_H[bin_index + 1])
    return math.exp(lo + u * (hi - lo))


def price_at(series: dict, t: float, E: float, lag_steps: int = 0):
    """(price, age in seconds, grid) as observations.build_for_market reads it, or None. `lag_steps` reads that many grid steps
    earlier (leak sensitivity: is a result carried by the newest grid stamp?)."""
    for kind in ('m', 'h', 'd'):
        s = series.get(kind)
        s = None if s is None else O.Series(*s)
        got = O._price_at(s, t - lag_steps * O.STEP[kind], E, kind)
        if got:
            return got[0], got[1], kind
    return None


def markets(cfg: Config) -> pl.DataFrame:
    """Eligible markets of both development datasets, dataset A first for an event listed in both."""
    frames, seen = [], set()
    for dataset in reversed(D.DATASETS):
        d = processed_dir(cfg, dataset)
        m = pl.read_parquet(d / 'markets.parquet', columns=['cid', 'event_id', 'category', 'calib', 'start_ts', 'end_ts', 'closed_ts',
                                                            'fees_enabled'])
        ev = pl.read_parquet(d / 'events.parquet', columns=['event_id', 'title', 'neg_risk', 'partial'])
        m = m.filter(pl.col('calib') & ~pl.col('category').is_in(list(SPORTS)) & pl.col('start_ts').is_not_null()
                     & pl.col('closed_ts').is_not_null() & pl.col('end_ts').is_not_null() & (pl.col('end_ts') < D.HOLDOUT_FLOOR_TS)
                     & ~pl.col('event_id').is_in(list(seen)))
        m = m.join(ev, on='event_id', how='left').with_columns(pl.lit(dataset).alias('dataset'))
        seen |= set(m['event_id'].unique().to_list())
        frames.append(m)
    out = pl.concat(frames, how='vertical_relaxed').sort('cid')
    return out.with_columns(pl.Series('family', [family_of(t) for t in out['title']]),
                            pl.Series('domain', [D.domain_of(c, s, e) for c, s, e in zip(out['category'], out['start_ts'], out['end_ts'])]))


def observations_for(m: dict, series: dict, *, lag_steps: int = 0, seed: int = SEED) -> tuple[list, dict]:
    """(rows, exclusions) of one market."""
    rows, why = [], {}
    for i, name in enumerate(BINS):
        for k in range(DRAWS):
            u = draw_hours(m['cid'], i, k, seed)
            t = int(m['end_ts'] - u * 3600)

            def skip(reason):
                why[(name, reason)] = why.get((name, reason), 0) + 1
            if m['start_ts'] > t - MIN_AGE_S:
                skip('too_young')
            elif m['closed_ts'] <= t:
                skip('closed_before_t')
            elif t >= D.HOLDOUT_FLOOR_TS:
                skip('inside_holdout_margin')
            else:
                got = price_at(series, t, m['end_ts'], lag_steps)
                if got is None:
                    skip('no_price_at_t')
                    continue
                rows.append({'feature_t': t - lag_steps * O.STEP[got[2]], 'cid': m['cid'], 'event_id': m['event_id'], 'family': m['family'], 'category': m['category'],
                             'domain': m['domain'], 'dataset': m['dataset'], 'horizon': name, 'draw': k, 't': t, 'E': m['end_ts'],
                             'u': (m['end_ts'] - t) / 3600, 'closed_ts': m['closed_ts'], 'p': got[0], 'age_s': got[1],
                             'price_kind': got[2], 'is_sport': False})
    return rows, why


FEATURE_NAMES = F.PRICE_ANTI + F.PRICE_SYM + F.CROSS_ANTI


def build(cfg: Config, *, lag_steps: int = 0, progress=print) -> tuple[pl.DataFrame, dict]:
    """Every drawn observation with its point-in-time features. No outcome."""
    mk = markets(cfg)
    rows, why = [], {}
    for dataset in D.DATASETS:
        sub = mk.filter(pl.col('dataset') == dataset)
        store = D.SeriesStore(cfg, dataset)
        groups = D._siblings(cfg, dataset, store)
        for m in sub.iter_rows(named=True):
            series = store.get(m['cid'])
            got, miss = observations_for(m, series, lag_steps=lag_steps)
            for k, v in miss.items():
                why[k] = why.get(k, 0) + v
            g = groups.get(m['event_id'])
            for r in got:
                # features see what the price sees: with a lagged price they stop at the same earlier stamp
                at = r.pop('feature_t')
                feat = F.price_features(series, at)
                if g and r['cid'] in g:
                    feat.update(F.cross_features(r['cid'], g, at))
                rows.append(r | {n: float(feat.get(n, np.nan)) for n in FEATURE_NAMES})
        progress(f'observations: {dataset} done, {len(rows)} rows so far')
    frame = pl.DataFrame(rows, infer_schema_length=None).sort(['t', 'cid', 'horizon', 'draw'])
    counts = {'markets': mk.height, 'events': mk['event_id'].n_unique(), 'families': mk['family'].n_unique(),
              'excluded': {f'{b}|{r}': v for (b, r), v in sorted(why.items())}}
    return frame, counts
