"""Seven days of recorded trades per market: the price-history features of CT-D and CT-E, and the last trade price used to test the
trade-price / book-midpoint mismatch.

Both tokens of a market are read: a trade of the second outcome at q is a price 1 - q of the first (the two books mirror each
other), so the last trade price is the latest one of the market, not only of its first token.

This is the only Vike traffic of CONTINUOUS-4. It runs after the campaign's daily run, under its own cap, inside the shared daily
quota and its reserve, and it stops for good on a refusal (its own latch or the campaign's).

ASSUMPTION (labelled, not verified): a grid point is the price of the last recorded trade at or before the stamp, carried forward
until the next trade, as a price history is. Where the recorder was silent this can be older than it looks. Before the first
recorded trade there is no point. Nothing is interpolated.
"""
from __future__ import annotations

import numpy as np
import polars as pl

from ..em2 import features as F
from ..vike_research.client import DAILY_LIMIT, DAILY_RESERVE, Stop, Vike

DAY = 86_400
DAYS = 8                        # 7 days of look-back plus the age allowance of a daily point
CHUNK = 100
OWN_DAILY_CAP = 90              # requests of CONTINUOUS-4 per UTC day: two instants, so a missed day can catch up
MARGIN = 25                     # left over after ours, on top of the provider reserve, for anything of the campaign still to come
GRID_STARTS = {'m': 2 * DAY, 'h': 14 * DAY, 'd': None}      # window before the scheduled end, as the development history had it


class NoBudget(Stop):
    """The shared daily quota cannot carry this fetch today."""


def plan(pairs: list) -> list[list[str]]:
    """(first token, second token) of each market -> request chunks of at most CHUNK tokens, a market never split."""
    ordered, per = sorted(set(pairs)), CHUNK // 2
    return [[token for pair in ordered[i:i + per] for token in pair] for i in range(0, len(ordered), per)]


def windows(instant: int) -> list[tuple[int, int]]:
    return [((instant - (k + 1) * DAY) * 1000, (instant - k * DAY) * 1000) for k in range(DAYS)]


def budget_left(now: float, campaign, own_today: int) -> int:
    """Requests CONTINUOUS-4 may still send today: its own cap, and what the shared account has left after the reserve."""
    used = campaign.requests_today(now) + own_today
    shared = DAILY_LIMIT - DAILY_RESERVE - MARGIN - used
    seen = campaign.quota_remaining(now)
    if seen is not None:
        shared = min(shared, seen - DAILY_RESERVE - MARGIN - own_today)
    return max(0, min(OWN_DAILY_CAP - own_today, shared))


def fetch(vike: Vike, instant: int, pairs: list, budget: int) -> dict:
    """first token -> trades of its market [(seconds, price of the first outcome, size, side)] at or before the instant. Raises NoBudget before the first request when the
    plan alone exceeds the budget; raises Stop if a window could not be completely read (nothing partial is ever used)."""
    chunks = plan(pairs)
    first_of = {second: first for first, second in pairs}
    need = len(chunks) * DAYS
    cached = sum(vike.cache_path('/v1/polymarket/events', _params(c, a, b)).exists() for c in chunks for a, b in windows(instant))
    if need - cached > budget:
        raise NoBudget(f'trade history needs about {need - cached} requests, {budget} are allowed now')
    out: dict = {first: [] for first, _ in pairs}
    spent_before = vike.used_today()
    for n, chunk in enumerate(chunks):
        for a, b in windows(instant):
            rows, cursor = [], None
            while True:
                params = _params(chunk, a, b) | ({'cursor': cursor} if cursor else {})
                if not vike.cache_path('/v1/polymarket/events', params).exists() and vike.used_today() - spent_before >= budget:
                    raise NoBudget(f'trade history pages passed the {budget} requests allowed now')
                page = vike.get(f'continuous4 trades {instant} #{n}', '/v1/polymarket/events', params)
                rows += page['events']
                if not page.get('has_more'):
                    break
                cursor = page.get('next_cursor')
                if not cursor:
                    raise Stop('a trade window was cut off without a cursor')
            for e in rows:
                if e['event_type'] == 'trade' and int(e['local_ts']) <= instant * 1000 and 0.0 < float(e['price']) < 1.0:
                    token, price, side = str(e['token_id']), float(e['price']), e.get('side')
                    if token in first_of:                       # a trade of the second outcome, seen from the first
                        token, price = first_of[token], round(1 - price, 6)
                        side = {'buy': 'sell', 'sell': 'buy'}.get(side, side)
                    out[token].append((int(e['local_ts']) / 1000, price, float(e['size']), side))
    return {t: sorted(v, key=lambda x: x[0]) for t, v in out.items()}


def _params(chunk: list, from_ms: int, to_ms: int) -> dict:
    return {'token_ids': ','.join(chunk), 'from_ms': str(from_ms), 'to_ms': str(to_ms), 'event_type': 'trade', 'limit': '50000'}


def grid(trades: list, step: int, first: float, last: int) -> tuple[np.ndarray, np.ndarray]:
    """(stamps, prices) every `step` seconds on the UTC grid from `first` to `last`, each the last trade at or before the stamp."""
    if not trades:
        return np.array([]), np.array([])
    ts = np.array([t[0] for t in trades])
    price = np.array([t[1] for t in trades])
    start = int(np.ceil(max(first, ts[0]) / step)) * step
    stamps = np.arange(start, last + 1, step, dtype=float)
    return stamps, price[np.searchsorted(ts, stamps, side='right') - 1]


def series(trades: list, instant: int, end_ts: int) -> dict:
    """The three grids of em2.features, with the coverage windows of the development data (five-minute: two days before the end)."""
    lo = instant - DAYS * DAY
    return {kind: grid(trades, F.STEP[kind], lo if back is None else max(lo, end_ts - back), instant)
            for kind, back in GRID_STARTS.items()}


def complete_groups(snapshot: dict) -> set:
    """Weather events whose every listed bracket was admitted: only those can carry the neg-risk cross-market features. Culture
    events are sampled, so never complete."""
    bad = {(x['city'], x['obs_date']) for x in snapshot.get('weather_listing', []) if x.get('reason')}
    seen = {(x['city'], x['obs_date']) for x in snapshot.get('weather_listing', [])}
    return {f'wx:{c}:{d}' for c, d in seen - bad}


def features(rows: list, trades: dict, instant: int, groups: set) -> pl.DataFrame:
    """One line per market: cid, p_trade (last trade of the first token at or before the instant), its age and the CT-D features."""
    grids = {r['cid']: series(trades.get(r['token_a'], []), instant, r['end_ts']) for r in rows}
    siblings: dict = {}
    for r in rows:
        if r['event_id'] in groups:
            siblings.setdefault(r['event_id'], {})[r['cid']] = {'daily': grids[r['cid']]['d'], 'start_ts': None, 'closed_ts': None}
    out = []
    names = F.PRICE_ANTI + F.PRICE_SYM + F.CROSS_ANTI
    for r in rows:
        own = trades.get(r['token_a'], [])
        feat = F.price_features(grids[r['cid']], instant)
        group = siblings.get(r['event_id'])
        if group and len(group) > 1:
            feat.update(F.cross_features(r['cid'], group, instant))
        out.append({'cid': r['cid'], 'p_trade': own[-1][1] if own else None, 'trade_age_s': instant - own[-1][0] if own else None,
                    'first_trade_age_s': instant - own[0][0] if own else None, 'trades_8d': len(own)}
                   | {n: float(feat.get(n, np.nan)) for n in names})
    schema = {'cid': pl.Utf8, 'p_trade': pl.Float64, 'trade_age_s': pl.Float64, 'first_trade_age_s': pl.Float64, 'trades_8d': pl.Int64}
    return pl.DataFrame(out, schema=schema | {n: pl.Float64 for n in names})
