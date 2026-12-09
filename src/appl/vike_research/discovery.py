"""Outcome-blind discovery: listing rows by slug words. A listing row has no outcome, status or price field after projection.

The sampling frame is therefore the slug words below, ordered by a hash of the word, never by price, volume or result.
"""
from __future__ import annotations

import gzip
import hashlib
import json
from datetime import datetime, timezone

from .client import Stop, Vike, day_ms
from . import STATE

FIRST_END = day_ms(datetime(2026, 11, 18).date())
# Cities of Polymarket's daily temperature series. Order of acquisition: sha256, so a budget stop cannot favour any city.
CITIES = ('nyc', 'chicago', 'miami', 'dallas', 'atlanta', 'seattle', 'toronto', 'london', 'paris', 'madrid', 'milan', 'munich',
          'warsaw', 'ankara', 'seoul', 'tokyo', 'shanghai', 'beijing', 'singapore', 'wellington', 'buenos aires', 'sao paulo',
          'lucknow', 'tel aviv', 'austin', 'denver', 'houston', 'los angeles', 'san francisco', 'amsterdam')
CULTURE_WORDS = ('box office', 'opening weekend', 'netflix', 'spotify', 'rotten tomatoes', 'views', 'youtube', 'mrbeast', 'oscars',
                 'emmys', 'grammy', 'golden globe', 'game awards', 'nominated', 'album', 'song', 'movie', 'tweets', 'gta', 'taylor')
OTHER_WORDS = ('fed', 'cpi', 'inflation', 'gdp', 'unemployment', 'election', 'approval', 'poll', 'ceasefire', 'strike', 'tariff',
               'openai', 'model released', 'ipo', 'earnings')


def order(words, salt: str) -> list:
    return sorted(words, key=lambda w: hashlib.sha256(f'{salt}:{w}'.encode()).hexdigest())


def listing(v: Vike, query: str, *, max_pages: int, closed: bool, until_end_ms: int = FIRST_END) -> list:
    """Pages of one query, newest end date first, stopped once the rows are older than `until_end_ms`."""
    out = []
    for page in range(max_pages):
        params = {'query': query, 'limit': 100} | ({'offset': 100 * page} if page else {}) | ({'closed': 'true'} if closed else {})
        rows = v.get(f'list {query} p{page}', '/v1/polymarket/markets', params)
        out += rows
        if len(rows) < 100 or min(r['end_date'] for r in rows) < until_end_ms:
            break
    return out


# The historical samples (VIKE-EXP-1 decision table, preflight picks) are rebuilt from the listing pages cached BEFORE this instant.
# Pages cached by the daily replay and by technical checks from 2026-12-09 on are never read back into them, so a frozen decision
# table keeps reproducing whatever the daily command caches (amendment REPLAY-1-A17).
HISTORICAL_CACHE_UNTIL = '2026-12-09'


def cached_listings() -> dict:
    """condition_id -> listing row (+ the query words that found it), from the listing pages cached before HISTORICAL_CACHE_UNTIL."""
    out = {}
    for path in sorted((STATE / 'cache').glob('markets__*.json.gz')):
        with gzip.open(path, 'rt') as f:
            d = json.load(f)
        query = d['params'].get('query')
        if query is None or d.get('utc', '') >= HISTORICAL_CACHE_UNTIL:
            continue
        for r in d['body']:
            out.setdefault(r['condition_id'], r | {'queries': set()})['queries'].add(query)
    return out


def weather(v: Vike, cities: int = 20, max_pages: int = 6, progress=print) -> None:
    for city in order(CITIES, 'weather-city')[:cities]:
        try:
            rows = listing(v, f'highest temperature {city}', max_pages=max_pages, closed=False)
        except Stop as exc:
            progress(f'stopped at {city}: {exc}')
            return
        last = datetime.fromtimestamp(min((r['end_date'] for r in rows), default=0) / 1000, timezone.utc).date()
        progress(f'{city}: {len(rows)} rows, oldest end {last}')
