"""Vike Polymarket archive access (read-only data, personal research licence).

Everything goes through ingestion/http.py. Documentation read 2026-11-30:
  https://vike.io/docs/endpoints/data/polymarket/archive-datasets/
  * manifest.json and samples need no key; /v1/polymarket/archive/* needs X-API-KEY.
  * Files are whole-day (or whole-category / whole-series) Parquet; the docs say to download whole files.
    manifest.json states range_requests=true. Whether signed URLs honour Range is verified by measurement,
    never assumed (see measure_range_support).
  * Licence: personal, non-commercial use under Vike Terms section 7. It does not authorise any direct
    automated collection from Polymarket and says nothing about redistribution of the files.
"""
from __future__ import annotations

import contextlib
import json
from pathlib import Path

from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import BudgetExceeded, DownloadLedger

BASE = 'https://data.vike.io'
STREAMS = ('book_events', 'trades', 'l1_quotes')
LICENCE = {'name': 'Vike Terms of Service, section 7', 'url': 'https://vike.io/data/licensing',
           'scope': 'personal, non-commercial research; not for passing on',
           'attribution': '© Vike (vike.io)'}


def _params(stream, date=None, date_from=None, date_to=None, category=None, asset=None, tenor=None):
    if stream not in STREAMS:
        raise ValueError('unknown archive stream')
    out = {'stream': stream}
    for key, value in (('date', date), ('from', date_from), ('to', date_to), ('category', category),
                       ('asset', asset), ('tenor', tenor)):
        if value is not None:
            out[key] = str(value)
    return out


def fetch_manifest(client):
    """Public manifest (no key): every partition with its row count and byte size."""
    return client.get_json(f'{BASE}/archive/manifest.json')


def list_datasets(client, stream, **filters):
    return client.get_json(f'{BASE}/v1/polymarket/archive/datasets', _params(stream, **filters))


def request_download_url(client, stream, *, date, category=None, asset=None, tenor=None):
    """Ask the API for a time-limited download URL (one ordinary request); never guess one.

    The URL is a credential, so it is registered with the client and returned, never logged or persisted.
    """
    params = _params(stream, date=date, category=category, asset=asset, tenor=tenor)
    payload = client.get_json(f'{BASE}/v1/polymarket/archive/url', params)
    url = payload.get('url') if isinstance(payload, dict) else None
    if not isinstance(url, str):
        raise ValueError('archive url response did not contain a url')
    client.grant_signed_download(url)
    return url, {k: v for k, v in payload.items() if k != 'url'}


@contextlib.contextmanager
def accounted_client(cfg, label, reserve_bytes, requests_per_second=1.0):
    """A client whose every decoded byte is reserved in, and reconciled against, the cumulative ledger.

    Enforces the active profile's cumulative budget plus its daily and per-session byte caps. The reservation
    is conservative: it is counted in full if the process dies.
    """
    profile = cfg.resource_profile
    session_cap = profile.get('session_download_cap_gb')
    daily_cap = profile.get('daily_download_cap_gb')
    if session_cap is not None and reserve_bytes > session_cap * 1e9:
        raise BudgetExceeded('requested reservation exceeds the per-session cap')
    ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
    ident = ledger.reserve(label, int(reserve_bytes), cfg.budgets.max_download_gb,
                           daily_cap_bytes=None if daily_cap is None else int(daily_cap * 1e9))
    client = ReadOnlyClient(requests_per_second=requests_per_second, max_retries=1,
                            max_download_bytes=int(reserve_bytes), max_response_bytes=64_000_000)
    try:
        yield client
    finally:
        try:
            ledger.finalize_reservation(ident, client.bytes_downloaded)
        finally:
            client.close()


def download_partition(cfg, label, stream, *, date, category=None, asset=None, tenor=None, dest_dir=None, expected_bytes=None):
    """Download one whole partition through the accounted client and return an auditable record.

    The returned digest and byte counts are what the L3 evidence contract binds to. Transferred bytes are
    measured from the stream, not taken from the manifest.
    """
    import hashlib
    dest_dir = Path(dest_dir or cfg.path('data', 'archive', 'vike'))
    name = f"{stream}__{date}__{category or (asset and f'{asset}-{tenor}') or 'all'}.parquet"
    dest = dest_dir / name
    reserve = int((expected_bytes or 0) * 1.02) + 2_000_000 if expected_bytes else 50_000_000
    with accounted_client(cfg, label, reserve) as client:
        url, meta = request_download_url(client, stream, date=date, category=category, asset=asset, tenor=tenor)
        limit = int(meta.get('bytes', expected_bytes or reserve) * 1.01) + 1_000_000
        before = client.bytes_downloaded
        out = client.download_file(url, dest, max_bytes=min(limit, reserve - before))
        transferred = client.bytes_downloaded - before
    digest = hashlib.sha256(dest.read_bytes()).hexdigest() if dest.stat().st_size < 600_000_000 else _digest_streaming(dest)
    return {'path': str(dest), 'stream': stream, 'date': date, 'category': category, 'layout': meta.get('layout'),
            'manifest_bytes': meta.get('bytes'), 'manifest_rows': meta.get('rows'), 'file_bytes': dest.stat().st_size,
            'transferred_bytes': transferred, 'status': out['status'], 'sha256': digest, 'licence': LICENCE}


def _digest_streaming(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, 'rb') as handle:
        for chunk in iter(lambda: handle.read(1 << 22), b''):
            h.update(chunk)
    return h.hexdigest()


MARKET_FIELDS = ('condition_id', 'end_date', 'token_ids', 'neg_risk', 'tick_size', 'slug')   # outcome-blind projection


def lookup_markets(client, condition_ids, *, quota_reserve=25, checkpoint=None):
    """One request per condition. Keeps only outcome-blind fields; stops before the daily quota reserve.

    The provider's `closed` and `active` flags are derived from on-chain resolution and are therefore dropped
    here, so that no resolution status enters the candidate manifest before the design is frozen.
    Each result is appended to `checkpoint` (a JSONL path) immediately, so an interruption loses nothing, and
    conditions already in the checkpoint are not requested again.
    """
    done = {}
    if checkpoint and Path(checkpoint).exists():
        for line in Path(checkpoint).read_text().splitlines():
            if line.strip():
                row = json.loads(line)
                done[row['condition_id']] = row
    stopped = None
    for cid in condition_ids:
        if cid in done:
            continue
        remaining = client.last_quota.get('x-vike-quota-remaining')
        if remaining is not None and int(remaining) <= quota_reserve:
            stopped = f'daily quota reserve reached ({remaining} remaining)'
            break
        rows = client.get_json(f'{BASE}/v1/polymarket/markets/{cid}')
        row = ({k: rows[0].get(k) for k in MARKET_FIELDS} | {'source': rows[0].get('source')}) if rows else \
            {'condition_id': cid, 'unknown': True}
        done[cid] = row
        if checkpoint:
            with Path(checkpoint).open('a') as handle:
                handle.write(json.dumps(row, sort_keys=True) + '\n')
    return done, stopped
