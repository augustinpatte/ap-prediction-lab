"""The decision table of VIKE-EXP-1: one row per market and instant, with quotes and features. No outcome is read here."""
from __future__ import annotations

import collections
import gzip
import json

import polars as pl

from . import STATE, books, quotes
from .client import Vike


def window_rows(vike: Vike, wanted: set) -> dict:
    """(t, token) -> recorded rows, from the cached pages of completed windows only (no request)."""
    complete = {(w['t'], tok) for w in quotes.done() if w['complete'] for tok in w['tokens']}
    out: dict = {}
    for path in sorted((STATE / 'cache').glob('events__*.json.gz')):
        with gzip.open(path, 'rt') as f:
            d = json.load(f)
        p = d['params']
        if 'event_type' in p or p.get('limit') != '50000':
            continue
        t = int(p['from_ms']) // 1000 + quotes.BEFORE_S
        if int(p['to_ms']) // 1000 != t + quotes.AFTER_S:
            continue
        for e in d['body']['events']:
            key = (t, str(e['token_id']))
            if key in wanted and key in complete:
                out.setdefault(key, []).append(e)
    return out


def build(rows: pl.DataFrame) -> tuple[pl.DataFrame, dict]:
    """Adds quote, execution and feature columns. Rows whose window was never fetched are dropped and counted."""
    complete = {(w['t'], tok) for w in quotes.done() if w['complete'] for tok in w['tokens']}
    wanted = {(r['t'], r['token_a']) for r in rows.iter_rows(named=True)}
    events = window_rows(Vike('campaign'), wanted)
    out, why = [], collections.Counter()
    nan = float('nan')
    for r in rows.iter_rows(named=True):
        key = (r['t'], r['token_a'])
        if key not in complete:
            why['window_not_fetched'] += 1
            continue
        read = books.reading(events.get(key, []), r['t'])
        q, q6, ex, ft = read['quote'], read['quote_600s'], read['execution'], read['features']
        why['quote:' + (read['quote_reason'] if events.get(key) else 'no_row_in_window')] += 1
        out.append(r | {
            'p': None if q is None else q['mid'], 'bid': None if q is None else q['bid'], 'ask': None if q is None else q['ask'],
            'age_s': None if q is None else q['age_s'],
            'p_600': None if q6 is None else q6['mid'], 'spread_600': None if q6 is None else q6['ask'] - q6['bid'],
            'x_bid': None if ex is None else ex['bid'], 'x_ask': None if ex is None else ex['ask'],
            'x_bid_size': None if ex is None else ex['bid_size'], 'x_ask_size': None if ex is None else ex['ask_size'],
            'x_ts': None if ex is None else ex['ts_ms'] / 1000,
            'has_book': ft is not None} | {n: (nan if ft is None else ft[n]) for n in books.ODD + books.EVEN})
    frame = pl.DataFrame(out, infer_schema_length=None)
    return frame, dict(why)


def coverage(frame: pl.DataFrame) -> dict:
    """Outcome-blind availability of the quote, the book, execution and each feature."""
    scored = frame.filter(pl.col('p').is_not_null() & (pl.col('ask') - pl.col('bid') <= 0.10 + 1e-9))
    n = frame.height
    share = lambda c: round(float(c) / n, 4) if n else None
    return {'rows': n, 'events': frame['event_id'].n_unique(),
            'quote_within_60s': share(frame['p'].is_not_null().sum()), 'quote_within_600s': share(frame['p_600'].is_not_null().sum()),
            'scored_rows_spread_le_0.10': scored.height, 'scored_events': scored['event_id'].n_unique() if scored.height else 0,
            'verified_book_at_t': share(frame['has_book'].sum()), 'execution_quote': share(frame['x_ts'].is_not_null().sum()),
            'features': {c: share(frame[c].is_finite().sum()) for c in books.ODD + books.EVEN}}
