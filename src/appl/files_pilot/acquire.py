"""The pilot's only network traffic: one link request per file, then byte ranges on that link. Read-only, GET only.

The link is a credential: it lives in this process only, never in a file, a log or an exception message. A refusal latches and
ends every later link request (registration, `requests.refusal`). Every byte is reserved in this worktree's download ledger.
"""
from __future__ import annotations

import hashlib
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import yaml

from ..ingestion.http import AccessRefused, HTTPStatusError, ReadOnlyClient
from ..ingestion.storage import DownloadLedger
from ..ingestion.vike import BASE, request_download_url
from . import CONTINUOUS, MAIN, REGISTRATION, ROOT, STATE, remote, targets
from .budget import Budget

COLUMNS = {'book_events': ['token_id', 'ts', 'local_ts', 'seq', 'event_type', 'is_snapshot', 'side', 'price', 'size', 'best_bid',
                           'best_ask', 'bids', 'asks', 'status', 'is_synthetic'],
           'l1_quotes': ['token_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size'],
           'trades': ['token_id', 'condition_id', 'ts', 'local_ts', 'seq', 'price', 'size', 'side']}
LATCH = STATE / 'refused.json'
LOG = STATE / 'requests.jsonl'


class Stop(RuntimeError):
    pass


def registration() -> dict:
    return yaml.safe_load(REGISTRATION.read_text())


def manifest() -> dict:
    return json.loads((STATE / 'manifest.json').read_text())


def manifest_entry(doc: dict, date: str, stream: str, category: str) -> dict:
    for e in doc['categories']:
        if e['date'] == date and e['category'] == category and stream in e['streams']:
            return e['streams'][stream]
    raise Stop(f'the manifest lists no {stream} file for {category} on {date}')


def budget() -> Budget:
    return Budget(registration(), [MAIN, CONTINUOUS, ROOT], ROOT / 'data/download_ledger.json',
                  MAIN / 'data/resource_profile.json', ROOT)


def folder(date: str, stream: str, category: str) -> Path:
    return STATE / 'files' / f'{date}__{category}__{stream}'


def _log(row: dict) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with LOG.open('a') as handle:
        handle.write(json.dumps({'utc': datetime.now(timezone.utc).isoformat(timespec='seconds')} | row, sort_keys=True) + '\n')


def link_requests_today() -> int:
    day = datetime.now(timezone.utc).date().isoformat()
    lines = LOG.read_text().splitlines() if LOG.exists() else []
    return sum(1 for r in map(json.loads, lines) if r['event'] == 'link_request' and r['utc'].startswith(day))


def guard_date(date: str, category: str, stream: str) -> None:
    """Only the registered dates, categories and streams can be requested. A before B."""
    reg = registration()
    names = {reg['dates']['A']: 'A', reg['dates']['B']: 'B'}
    if date not in names:
        raise Stop(f'{date} is not a registered pilot date')
    if category not in reg['requests']['categories'] or stream not in {s.split()[0] for s in reg['requests'][names[date]]}:
        raise Stop(f'{category} {stream} is not registered for date {names[date]}')
    if names[date] == 'B':
        unfinished = [s.split()[0] + ' ' + c for s in reg['requests']['A'] for c in reg['requests']['categories']
                      if not (folder(reg['dates']['A'], s.split()[0], c) / 'record.json').exists()]
        if unfinished:
            raise Stop(f'date A is not complete ({", ".join(unfinished)}): B is not requested yet')


def fetch(date: str, stream: str, category: str, transport=None) -> dict:
    """Download the registered part of one file. A completed file is never requested again."""
    guard_date(date, category, stream)
    dest = folder(date, stream, category)
    if (dest / 'record.json').exists():
        return json.loads((dest / 'record.json').read_text())
    if LATCH.exists():
        raise Stop(f'a refusal is on record, no further file is requested: {json.loads(LATCH.read_text())["detail"]}')
    reg = registration()
    cap = int(reg['budgets']['per_file_download_bytes'])
    entry = manifest_entry(manifest(), date, stream, category)
    size, columns = int(entry['bytes']), COLUMNS[stream]
    limit = min(size, cap) + 4_000_000                                       # footer and merge gaps
    guard = budget()
    before = guard.permit(limit)                                             # the estimate that must pass first
    if link_requests_today() >= reg['requests']['daily_link_requests_cap']:
        raise Stop('daily cap of link requests reached')
    store = remote.ChunkStore(dest / 'chunks', size)
    ledger = DownloadLedger(ROOT / 'data/download_ledger.json')
    reservation = ledger.reserve(f'continuous-5 {date} {category} {stream}', limit, guard.limits['cumulative'] / 1e9,
                                 daily_cap_bytes=guard.limits['today'])
    client = ReadOnlyClient(requests_per_second=2.0, max_retries=0, max_download_bytes=limit, max_response_bytes=2_000_000,
                            transport=transport)
    started = time.monotonic()
    try:
        _log({'event': 'link_request', 'date': date, 'stream': stream, 'category': category})
        try:
            url, meta = request_download_url(client, stream, date=date, category=category)
        except (AccessRefused, HTTPStatusError, RuntimeError) as exc:
            status = getattr(getattr(exc, 'response', None), 'status_code', None)
            if status is None and str(exc).endswith('HTTP 429'):             # the client reports a rate limit as a failed GET
                status = 429
            detail = f'HTTP {status}' if status else str(exc).split(' for ')[0][:80]
            if isinstance(exc, AccessRefused) or status in (401, 403, 429, 451):
                remote.save_json(LATCH, {'date': date, 'stream': stream, 'category': category, 'detail': detail,
                                         'utc': datetime.now(timezone.utc).isoformat(timespec='seconds')})
            _log({'event': 'refused', 'date': date, 'stream': stream, 'category': category, 'detail': detail,
                  'quota': client.last_quota})
            raise Stop(f'{stream} {category} {date}: {detail}. Not retried, not worked around.') from None
        _log({'event': 'link_served', 'date': date, 'stream': stream, 'category': category, 'quota': client.last_quota})
        if meta.get('bytes') not in (None, size):                            # a re-exported file: take the provider's current size
            size = int(meta['bytes'])
            store = remote.ChunkStore(dest / 'chunks', size)

        def get(a: int, b: int) -> None:
            part = store.path_for(a, b)
            try:
                out = client.download_file(url, part, max_bytes=b - a, byte_range=(a, b - 1))
            except Exception as exc:                        # never let a message that could carry the link reach a log
                detail = str(exc) if isinstance(exc, AccessRefused) else type(exc).__name__
                if isinstance(exc, AccessRefused) or '429' in str(exc):
                    remote.save_json(LATCH, {'date': date, 'stream': stream, 'category': category, 'detail': detail[:80],
                                             'utc': datetime.now(timezone.utc).isoformat(timespec='seconds')})
                _log({'event': 'range_failed', 'date': date, 'stream': stream, 'category': category, 'detail': detail[:80]})
                raise Stop(f'range download failed: {detail[:80]}') from None
            if out['status'] != 206 or out['bytes'] != b - a:
                part.unlink(missing_ok=True)
                raise Stop('the server did not return exactly the requested range')

        remote.footer_ranges(store, get)
        md = remote.parquet(store).metadata
        markets = targets.load(date, category) if stream != 'trades' else []
        if stream == 'l1_quotes':                                # the same markets as the full book, so that the two can be compared
            book = folder(date, 'book_events', category) / 'record.json'
            if not book.exists():
                raise Stop('book_events of this date and category is fetched first')
            kept = set(json.loads(book.read_text())['markets_taken'])
            markets = [m for m in markets if m['condition_id'] in kept]
        if stream == 'trades':
            chosen = {'taken': [], 'groups': list(range(md.num_row_groups)), 'bytes': 0}
        else:
            chosen = remote.select(md, markets, targets.order(markets), columns, cap)
        ranges = remote.merge([r for g in chosen['groups'] for r in remote.column_ranges(md, g, columns)])
        need = store.missing(ranges)
        planned = sum(b - a for a, b in need)
        estimate = guard.permit(max(0, planned - limit))                     # already reserved; anything beyond must pass too
        if planned + client.bytes_downloaded > limit:
            raise Stop(f'planned {planned / 1e6:.0f} MB passes the reservation of {limit / 1e6:.0f} MB')
        for a, b in need:
            get(a, b)
        record = {'date': date, 'stream': stream, 'category': category, 'file_bytes': size, 'file_rows': md.num_rows,
                  'manifest_rows': int(entry['rows']), 'manifest_bytes': int(entry['bytes']), 'row_groups': md.num_row_groups,
                  'row_groups_read': chosen['groups'], 'columns': columns, 'markets_available': len(markets),
                  'markets_taken': [markets[i]['condition_id'] for i in chosen['taken']],
                  'planned_bytes': planned, 'transferred_bytes': client.bytes_downloaded, 'range_requests': len(need) + 1,
                  'seconds': round(time.monotonic() - started, 1), 'estimate_before_download': before,
                  'estimate_after_footer': estimate,
                  'footer_sha256': hashlib.sha256(store.read(store.size - 8, 8)).hexdigest(),
                  'chunks_sha256': {p.name: _sha(p) for _, _, p in store.chunks()}}
        remote.save_json(dest / 'record.json', record)
        return record
    finally:
        ledger.finalize_reservation(reservation, client.bytes_downloaded)
        client.close()


def _sha(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as handle:
        for block in iter(lambda: handle.read(1 << 22), b''):
            h.update(block)
    return h.hexdigest()
