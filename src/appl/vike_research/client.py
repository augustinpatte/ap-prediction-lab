"""The campaign's one door to Vike: cached, counted, capped and outcome-separating.

  * a request for observations dated 2026-10-01..2026-11-15 is refused BEFORE it is sent;
  * the provider's `closed`, `active` and winner fields never reach a cache a model can read: settlement rows are split into
    an identity part (cached) and an outcome part written to STATE/sealed_outcomes.jsonl, read only by `outcomes.py`;
  * every network call is counted against the phase cap and the account's daily quota, with a reserve;
  * a refusal (401/403/429/451) latches: nothing more is requested.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import time
from datetime import date, datetime, timezone

from ..config import Config
from ..ingestion.http import AccessRefused, HTTPStatusError
from ..ingestion.vike import BASE, accounted_client
from ..multi_strategy.holdout_identity import PROTECTED
from ..multi_strategy.quota import QuotaState
from . import ROOT, STATE

DAILY_LIMIT, DAILY_RESERVE = 400, 25
PHASE_CAPS = {'pilot': (100, 100_000_000), 'campaign': (700, 900_000_000), 'replay': (300, 400_000_000), 'preflight': (40, 100_000_000)}
RATE_PER_SECOND = 1.0                                     # 60 a minute, under the documented 100
QUOTA_FILE = ROOT / 'data/multi_strategy/quota_state.json'
MARKET_KEEP = ('condition_id', 'slug', 'end_date', 'token_ids', 'neg_risk', 'tick_size', 'source', 'question', 'description',
               'resolution_source', 'outcomes', 'category', 'tags', 'event_id', 'event_slug', 'event_title')
SETTLEMENT_IDENTITY = ('condition_id', 'slug', 'token_ids', 'outcomes', 'question')
SETTLEMENT_OUTCOME = ('winning_index', 'winning_outcome', 'winning_token_id', 'payouts', 'resolved_ts_ms', 'resolved_block')


class Stop(RuntimeError):
    """A cap, a latch or a refusal. Whatever was already received is kept."""


class ProtectedWindow(PermissionError):
    pass


def day_ms(d: date) -> int:
    return int(datetime(d.year, d.month, d.day, tzinfo=timezone.utc).timestamp() * 1000)


PROTECTED_MS = (day_ms(PROTECTED[0]), day_ms(PROTECTED[1]) + 86_400_000)


def in_protected(ms) -> bool:
    return ms is not None and PROTECTED_MS[0] <= int(ms) < PROTECTED_MS[1]


def guard_window(from_ms: int, to_ms: int) -> None:
    """Refuse a window [from_ms, to_ms) that touches the sealed period."""
    if to_ms <= from_ms:
        raise ValueError('empty window')
    if from_ms < PROTECTED_MS[1] and to_ms > PROTECTED_MS[0]:
        raise ProtectedWindow(f'window {from_ms}..{to_ms} touches the sealed period {PROTECTED[0]}..{PROTECTED[1]}')


def project(path: str, body):
    """(what may be cached, outcome rows to seal, set of keys seen). Pure."""
    keys: set = set()
    if path.startswith('/v1/polymarket/markets'):
        for r in body:
            keys |= set(r)
        return [{k: r[k] for k in MARKET_KEEP if k in r} for r in body], [], keys
    if path.startswith('/v1/polymarket/settlements'):
        rows = body if isinstance(body, list) else body.get('settlements', [])
        for r in rows:
            keys |= set(r)
        identity = [{k: r[k] for k in SETTLEMENT_IDENTITY if k in r} for r in rows]
        sealed = [{'condition_id': str(r.get('condition_id', '')).lower(), 'token_ids': r.get('token_ids'),
                   **{k: r[k] for k in SETTLEMENT_OUTCOME if k in r}} for r in rows]
        if isinstance(body, list):
            return identity, sealed, keys
        return {'settlements': identity, 'has_more': body.get('has_more'), 'next_cursor': body.get('next_cursor')}, sealed, keys
    if path == '/v1/polymarket/orderbook':
        rows = [r for r in body if not in_protected(r.get('as_of_ts'))]
        for r in body:
            keys |= set(r)
        return rows, [], keys
    if path == '/v1/polymarket/events':
        rows = body.get('events', [])
        for r in rows[:50]:
            keys |= set(r)
        kept = [r for r in rows if not (in_protected(r.get('ts')) or in_protected(r.get('local_ts')))]
        return {'events': kept, 'has_more': body.get('has_more'), 'next_cursor': body.get('next_cursor')}, [], keys
    return body, [], set(body) if isinstance(body, dict) else set()


class Vike:
    def __init__(self, phase: str, cfg: Config | None = None, state=STATE, transport_factory=None, storage=None):
        if phase not in PHASE_CAPS:
            raise ValueError('unknown phase')
        self.phase, self.cfg, self.state = phase, cfg or Config(ROOT), state
        self.max_requests, self.max_bytes = PHASE_CAPS[phase]
        self.cache = state / 'cache'
        self.log = state / 'requests.jsonl'
        self.latch = state / 'refused.json'
        self.sealed = state / 'sealed_outcomes.jsonl'
        self.quota = QuotaState(QUOTA_FILE if state == STATE else state / 'quota.json')
        if storage is None and state == STATE:                   # the real campaign folder is always under the active-storage ceiling
            from . import storage as _storage
            storage = _storage.real()
        self.storage = storage                                   # tests on a temporary folder pass their own guard, or none
        self._factory = transport_factory or (lambda label, reserve: accounted_client(self.cfg, label, reserve, RATE_PER_SECOND))
        self._next_slot = 0.0

    # -- bookkeeping -------------------------------------------------------------------------------
    def entries(self) -> list:
        if not self.log.exists():
            return []
        out = []
        for line in self.log.read_text().splitlines():
            try:
                out.append(json.loads(line))
            except ValueError:                                       # a blank or torn line from an interrupted run
                continue
        return out

    def used(self) -> tuple[int, int]:
        mine = [e for e in self.entries() if e['phase'] == self.phase]
        return len(mine), sum(e['bytes'] for e in mine)

    def used_today(self) -> int:
        day = datetime.now(timezone.utc).date().isoformat()
        return sum(1 for e in self.entries() if e['utc'].startswith(day))

    def _permit(self) -> None:
        if self.latch.exists():
            raise Stop('a provider refusal is on record; nothing more is requested')
        n, size = self.used()
        if self.phase != 'replay' and (n >= self.max_requests or size >= self.max_bytes):
            raise Stop(f'{self.phase} cap reached: {n} requests, {size / 1e6:.1f} MB')
        if self.phase == 'replay':
            today = [e for e in self.entries() if e['phase'] == 'replay' and e['utc'].startswith(datetime.now(timezone.utc).date().isoformat())]
            if len(today) >= self.max_requests or sum(e['bytes'] for e in today) >= self.max_bytes:
                raise Stop('replay daily cap reached')
        ok, why = self.quota.permit(DAILY_RESERVE)
        if not ok:
            raise Stop(why)
        if self.storage is not None:
            self.storage.permit()                                # amendment A17: the 10 GB active-storage ceiling, request by request

    # -- one request -------------------------------------------------------------------------------
    def cache_path(self, path: str, params: dict):
        key = hashlib.sha256(json.dumps([path, params], sort_keys=True).encode()).hexdigest()[:24]
        return self.cache / f'{path.split("/")[3] if path.count("/") > 2 else "x"}__{key}.json.gz'

    def get(self, label: str, path: str, params: dict | None = None, *, fresh: bool = False, outcome_cids: set | None = None):
        """One cached, counted GET. For a settlement route, outcome rows are sealed ONLY for `outcome_cids` (the frozen sample);
        every other row's outcome is discarded here and never written."""
        params = {k: str(v) for k, v in (params or {}).items()}
        if 'from_ms' in params or 'to_ms' in params:
            if not ('from_ms' in params and 'to_ms' in params):
                raise ValueError('both ends of a window are required')
            guard_window(int(params['from_ms']), int(params['to_ms']))
        if path == '/v1/polymarket/orderbook':
            if 'ts' not in params:
                raise ProtectedWindow('an orderbook request without ts could return a sealed-period snapshot')
            guard_window(int(params['ts']), int(params['ts']) + 1)
        if path == '/v1/polymarket/market_stats':
            raise Stop('market_stats returns first and last timestamps, which may fall in the sealed period: not used')
        stored = self.cache_path(path, params)
        if path.startswith('/v1/polymarket/settlements'):
            if outcome_cids is None:
                raise ValueError('a settlement request must name the conditions whose outcomes may be kept')
        if stored.exists() and not fresh:
            with gzip.open(stored, 'rt') as f:
                return json.load(f)['body']
        self._permit()
        wait = self._next_slot - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        self._next_slot = time.monotonic() + 1.0 / RATE_PER_SECOND
        status, error, body, size, quota, notes = 200, None, None, 0, {}, {}
        n, used = self.used()
        reserve = 40_000_000 if self.phase == 'replay' else max(1_000_000, min(40_000_000, self.max_bytes - used))
        try:
            with self._factory(f'vike expanded {self.phase}: {label}', reserve) as client:
                client.max_retries = 0
                try:
                    body = client.get_json(f'{BASE}{path}', params or None)
                except AccessRefused as exc:
                    status, error = 'refused', str(exc).split(' for ')[0]
                except HTTPStatusError as exc:
                    status, error = exc.response.status_code, 'HTTP error'
                except RuntimeError as exc:
                    status, error = 'failed', str(exc).split(' failed after ')[-1][:160]
                    if '429' in error:
                        status = 'refused'
                finally:
                    size, quota, notes = client.bytes_downloaded, dict(client.last_quota), dict(client.last_notes)
        finally:
            entry = {'phase': self.phase, 'utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'label': label, 'path': path,
                     'params': {k: (v if len(v) < 80 else f'<{v.count(",") + 1} items>') for k, v in params.items()},
                     'status': status, 'error': error, 'bytes': size, 'quota': quota, 'notes': notes}
            self.state.mkdir(parents=True, exist_ok=True)
            out = None
            if body is not None:
                out, sealed, keys = project(path, body)
                wanted = {c.lower() for c in (outcome_cids or ())}
                sealed = [row for row in sealed if row['condition_id'] in wanted]
                entry['response_keys'] = sorted(keys)
                entry['rows'] = len(out) if isinstance(out, list) else len(next((v for v in out.values() if isinstance(v, list)), []))
                if sealed:
                    with self.sealed.open('a') as f:
                        for row in sealed:
                            f.write(json.dumps(row, sort_keys=True) + '\n')
            torn = self.log.exists() and self.log.stat().st_size and not self.log.read_bytes().endswith(b'\n')
            with self.log.open('a') as f:
                f.write(('\n' if torn else '') + json.dumps(entry, sort_keys=True) + '\n')
            self.quota.observe(quota, f'vike expanded: {label}')
        if status == 'refused':
            self.latch.write_text(json.dumps({'utc': entry['utc'], 'label': label, 'detail': error}) + '\n')
            raise Stop(f'{label}: refused ({error})')
        if error is not None:
            raise Stop(f'{label}: {status} {error}')
        if not stored.exists():               # a recorded response is evidence of an earlier sample: a fresh call never replaces it
            stored.parent.mkdir(parents=True, exist_ok=True)
            partial = stored.with_name(stored.name + '.part')      # an interrupted write must not leave a half page in the cache
            with gzip.open(partial, 'wt') as f:
                json.dump({'body': out, 'params': params, 'path': path, 'utc': entry['utc']}, f)
            partial.replace(stored)
            if self.storage is not None:
                self.storage.wrote(stored.stat().st_size + 1_000)        # the page and its log line
        return out

    # -- helpers ------------------------------------------------------------------------------------
    def events(self, label: str, tokens, from_ms: int, to_ms: int, *, event_type: str | None = None, max_pages: int = 6):
        """All rows of the window; (rows, complete). A window cut off by max_pages is reported, never silently used."""
        tokens = [str(t) for t in tokens]
        if not 1 <= len(tokens) <= 100:
            raise ValueError('1 to 100 tokens')
        params = {'token_ids': ','.join(tokens), 'from_ms': int(from_ms), 'to_ms': int(to_ms), 'limit': 50_000}
        if event_type:
            params['event_type'] = event_type
        rows, cursor = [], None
        for _ in range(max_pages):
            page = self.get(label, '/v1/polymarket/events', params | ({'cursor': cursor} if cursor else {}))
            rows.extend(page['events'])
            if not page.get('has_more'):
                return rows, True
            cursor = page.get('next_cursor')
            if not cursor:
                break
        return rows, False
