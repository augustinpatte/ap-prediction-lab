"""T9-A (amendment A2): the same minutes through two routes, the daily file and the REST /events route. Same markets, same day.

Run once. The REST answers are kept in this pilot's folder, so the comparison repeats offline.
"""
from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import datetime, timezone

import polars as pl

from ..ingestion.http import AccessRefused, HTTPStatusError, ReadOnlyClient
from ..ingestion.vike import BASE
from ..vike_research.client import guard_window
from . import STATE, acquire, remote, targets

MAX_REQUESTS = 6
REFUSED = STATE / 'refused_rest.json'


def record_refusal(category: str, detail: str) -> None:
    remote.save_json(REFUSED, {'route': '/v1/polymarket/events', 'category': category, 'detail': detail,
                               'utc': datetime.now(timezone.utc).isoformat(timespec='seconds')})
    acquire._log({'event': 'rest_refused', 'category': category, 'detail': detail})


def window() -> tuple[int, int, int, int]:
    t = targets.instant(acquire.registration()['dates']['A']) * 1000
    return t - 300_000, t + 300_000, t - 240_000, t + 240_000


def cached(category: str):
    return STATE / 'rest' / f'{category}.json.gz'


def fetch(category: str, tokens: list[str], transport=None) -> list[dict]:
    path = cached(category)
    if path.exists():
        with gzip.open(path, 'rt') as handle:
            return json.load(handle)
    if REFUSED.exists():
        raise acquire.Stop('the REST route refused this pilot once: it is not asked again')
    a, b, _, _ = window()
    guard_window(a, b)
    rows, cursor = [], None
    client = ReadOnlyClient(requests_per_second=1.0, max_retries=0, max_download_bytes=60_000_000, max_response_bytes=40_000_000,
                            transport=transport)
    try:
        while True:
            lines = acquire.LOG.read_text().splitlines() if acquire.LOG.exists() else []
            if sum('"rest_events"' in x for x in lines) >= MAX_REQUESTS:
                raise acquire.Stop('the registered number of REST requests is used up')
            params = {'token_ids': ','.join(tokens), 'from_ms': str(a), 'to_ms': str(b), 'limit': '50000'}
            if cursor:
                params['cursor'] = cursor
            acquire._log({'event': 'rest_events', 'category': category})
            try:
                page = client.get_json(f'{BASE}/v1/polymarket/events', params)
            except (AccessRefused, HTTPStatusError, RuntimeError) as exc:
                detail = str(exc).split(' for ')[0][:80] if isinstance(exc, AccessRefused) else type(exc).__name__
                if isinstance(exc, AccessRefused) or str(exc).endswith('HTTP 429'):
                    record_refusal(category, detail)
                raise acquire.Stop(f'REST events: {detail}. Not retried, not worked around.') from None
            acquire._log({'event': 'rest_answer', 'category': category, 'quota': client.last_quota, 'rows': len(page['events'])})
            rows += page['events']
            if not page.get('has_more'):
                break
            cursor = page['next_cursor']
    finally:
        client.close()
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, 'wt') as handle:
        json.dump(rows, handle)
    return rows


def identity(token, ts, lts, seq, kind, side, price, size) -> tuple:
    return (str(token), int(ts), int(lts), int(seq or 0), str(kind), str(side or ''), round(float(price or 0), 4),
            round(float(size or 0), 6))


def compare(rest: list[dict], files: list[tuple], start: int, end: int) -> dict:
    """Multisets of row identities inside [start, end) by receipt time. Status rows carry no price or size on either route."""
    norm = lambda side: '' if side in (None, 'none') else side
    theirs = Counter(identity(r['token_id'], r['ts'], r['local_ts'], r.get('seq'), r['event_type'], norm(r.get('side')),
                              r.get('price'), r.get('size')) for r in rest if start <= int(r['local_ts']) < end)
    mine = Counter(identity(t, ts, lts, seq, kind, norm(side), price, size) for t, ts, lts, seq, kind, side, price, size in files
                   if start <= lts < end)
    both = sum((theirs & mine).values())
    return {'rest_rows': sum(theirs.values()), 'file_rows': sum(mine.values()), 'identical_in_both': both,
            'share_of_rest': round(both / sum(theirs.values()), 6) if theirs else None,
            'share_of_file': round(both / sum(mine.values()), 6) if mine else None}


def run() -> dict:
    date = acquire.registration()['dates']['A']
    _, _, start, end = window()
    if REFUSED.exists():
        result = {'label': 'T9-A, amendment A2: not run', 'refusal': json.loads(REFUSED.read_text())}
        remote.save_json(STATE / 'results' / 'cross_route.json', result)
        return result
    out = {}
    for category in acquire.registration()['requests']['categories']:
        frame = (pl.scan_parquet(STATE / 'extract' / f'{date}__{category}__book_events.parquet')
                 .filter((pl.col('local_ts') >= start) & (pl.col('local_ts') < end))
                 .select('token_id', 'ts', 'local_ts', 'seq', 'event_type', 'side', 'price', 'size').collect())
        record = json.loads((acquire.folder(date, 'book_events', category) / 'record.json').read_text())
        tokens = [t for m in targets.load(date, category) if m['condition_id'] in set(record['markets_taken']) for t in m['tokens']]
        out[category] = compare(fetch(category, tokens), frame.rows(), start, end)
    result = {'label': 'T9-A, amendment A2: substitute for T9, part of no verdict', 'categories': out}
    remote.save_json(STATE / 'results' / 'cross_route.json', result)
    return result
