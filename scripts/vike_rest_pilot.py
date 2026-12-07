"""Bounded, one-off, read-only pilot of Vike's documented non-Parquet REST routes. Plan: reports/vike_rest/pilot_plan.yaml.

Every response is cached under data/vike_rest/pilot/ (never committed), so analysing again costs no request.
The caps (50 requests, 50 MB, quota reserve 25, no retry) are enforced here and survive a restart.

    .venv/bin/python scripts/vike_rest_pilot.py status                      local only
    .venv/bin/python scripts/vike_rest_pilot.py get LABEL PATH k=v ...      one request (or the cached answer)
"""
from __future__ import annotations

import collections
import hashlib
import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.config import Config  # noqa: E402
from appl.ingestion.http import AccessRefused, HTTPStatusError  # noqa: E402
from appl.ingestion.vike import BASE, accounted_client  # noqa: E402
from appl.multi_strategy import holdout_identity as H  # noqa: E402
from appl.multi_strategy.negrisk import structure_of  # noqa: E402
from appl.multi_strategy.quota import QuotaState  # noqa: E402

STATE = ROOT / 'data/vike_rest/pilot'
LOG = STATE / 'requests.jsonl'
LATCH = STATE / 'refused.json'
QUOTA_FILE = ROOT / 'data/multi_strategy/quota_state.json'      # the project's one record of the Vike quota
MAX_REQUESTS, MAX_BYTES, RESERVE = 50, 50_000_000, 25
ROUTES = ('markets', 'orderbook', 'events', 'market_stats')


class PilotStop(RuntimeError):
    pass


def entries() -> list[dict]:
    return [json.loads(x) for x in LOG.read_text().splitlines() if x.strip()] if LOG.exists() else []


def cache_path(route, params) -> Path:
    key = hashlib.sha256(json.dumps([route, params], sort_keys=True).encode()).hexdigest()[:20]
    return STATE / 'responses' / f'{route}__{key}.json'


def get(label: str, route: str, params: dict) -> dict:
    """Return {'body', 'meta'} for one documented GET. Cached answers cost nothing."""
    if route not in ROUTES:
        raise PilotStop(f'route not part of the pilot: {route}')
    params = {k: str(v) for k, v in params.items()}
    path = cache_path(route, params)
    if path.exists():
        return json.loads(path.read_text())
    if LATCH.exists():
        raise PilotStop('a provider refusal is on record; nothing more is requested')
    done = entries()
    used_bytes = sum(e['bytes'] for e in done)
    if len(done) >= MAX_REQUESTS or used_bytes >= MAX_BYTES:
        raise PilotStop(f'pilot cap reached ({len(done)} requests, {used_bytes} bytes)')
    quota = QuotaState(QUOTA_FILE)
    ok, why = quota.permit(RESERVE)
    if not ok:
        raise PilotStop(why)
    cfg = Config(ROOT)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    entry = {'label': label, 'route': route, 'params': {k: (v if len(v) < 90 else f'<{v.count(",") + 1} ids>') for k, v in params.items()}}
    body, status, error = None, 200, None
    with accounted_client(cfg, f'vike rest pilot: {label}', min(10_000_000, MAX_BYTES - used_bytes)) as client:
        client.max_retries = 0
        started = time.time()
        try:
            body = client.get_json(f'{BASE}/v1/polymarket/{route}', params)
        except AccessRefused as exc:
            status, error = 'refused', str(exc).split(' for ')[0]
            LATCH.write_text(json.dumps({'utc': datetime.now(timezone.utc).isoformat(), 'label': label, 'detail': error}) + '\n')
        except HTTPStatusError as exc:
            status, error = exc.response.status_code, exc.response.text[:300]
        except RuntimeError as exc:
            status, error = 'failed', str(exc).split(' failed after ')[-1][:200]
        finally:
            received = time.time()
            entry |= {'started': started, 'received': received, 'status': status, 'error': error, 'bytes': client.bytes_downloaded,
                      'quota': dict(client.last_quota), 'notes': dict(client.last_notes), 'requests': client.requests_made}
            with LOG.open('a') as f:
                f.write(json.dumps(entry, sort_keys=True) + '\n')
            quota.observe(client.last_quota, f'vike rest pilot: {label}')
    if error is not None:
        raise PilotStop(f'{label}: {status} {error}')
    if route == 'markets':      # outcome-blind projection: the provider derives `closed`/`active` from on-chain resolution
        body = [{k: r.get(k) for k in ('condition_id', 'slug', 'end_date', 'token_ids', 'neg_risk', 'tick_size')} | {'_keys': sorted(r)} for r in body]
    out = {'body': body, 'meta': entry}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(out))
    return out


# Category is NOT a field of the provider's market rows. These slug words are a pilot heuristic, not the registered universe.
CATEGORY_QUERY = {'election': 'politics', 'president': 'politics', 'ceasefire': 'geopolitics', 'openai': 'tech', 'fed': 'economy',
                  'ipo': 'finance', 'grammy': 'pop-culture', 'oscars': 'pop-culture', 'temperature': 'weather'}
NOT_WANTED = re.compile(r'(^|-)(btc|bitcoin|eth|ethereum|solana|xrp|crypto|nba|nfl|mlb|nhl|fifa|uefa|league|cup|ufc|tennis|golf|esports|cs2|dota)(-|$)')


def select(now: float) -> dict:
    """Admissible open markets from the cached listings, ordered by a hash of the condition id (never by price or liquidity)."""
    registry = H.ProtectedRegistry.from_json(json.loads((ROOT / 'data/protected/identity_registry.json').read_text()))
    consumed = json.loads((ROOT / 'data/prospective/snap1/consumed_ids.json').read_text())
    seen_c, seen_t, seen_f = set(consumed['conditions']), set(consumed['tokens']), set(consumed['families'])
    chosen, why, found = {}, collections.Counter(), {}
    for path in sorted((STATE / 'responses').glob('markets__*.json')):
        d = json.loads(path.read_text())
        category = CATEGORY_QUERY.get(d['meta']['params'].get('query'))
        for r in d['body']:
            # The provider's search matches substrings ("fed" found "stuffed"), so the word must also be a whole slug word.
            if category and re.search(rf"(^|-){d['meta']['params']['query']}s?(-|$)", r['slug']):
                found.setdefault(r['condition_id'], (category, r))
    for cid, (category, r) in found.items():
        slug, tokens, end = r['slug'], r['token_ids'], r['end_date'] / 1000.
        lead = (end - now) / 86400.
        ok, reasons = H.classify(registry, condition_id=cid, token_ids=tokens, slug=slug, scheduled_end=end)
        reason = ('excluded_category' if NOT_WANTED.search(slug) else
                  'holdout:' + reasons[0] if not ok else
                  'previously_studied' if cid.lower() in seen_c or set(tokens) & seen_t or H.slug_family(slug) in seen_f else
                  'unsupported_token_mapping' if structure_of(cid, tokens) is None else
                  'horizon' if not (lead > (1 if category == 'weather' else 31) and lead < 900) else None)
        if reason:
            why[reason] += 1
            continue
        chosen[cid] = {'condition_id': cid, 'category': category, 'slug': slug, 'tokens': tokens, 'end': end,
                       'order': hashlib.sha256(f'vike-rest-pilot-1:{cid}'.encode()).hexdigest()}
    return {'markets': sorted(chosen.values(), key=lambda m: m['order']), 'excluded': dict(why), 'listed': len(found)}


def status() -> dict:
    done = entries()
    return {'requests_used': len(done), 'requests_cap': MAX_REQUESTS, 'megabytes_used': round(sum(e['bytes'] for e in done) / 1e6, 3),
            'refusal': LATCH.exists(), 'quota_last_seen': done[-1]['quota'] if done else None}


if __name__ == '__main__':
    if len(sys.argv) > 1 and sys.argv[1] == 'get':
        out = get(sys.argv[2], sys.argv[3], dict(a.split('=', 1) for a in sys.argv[4:]))
        print(json.dumps(out['meta'], indent=1))
    else:
        print(json.dumps(status(), indent=1))
