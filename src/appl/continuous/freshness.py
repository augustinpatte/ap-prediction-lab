"""FRESHNESS-PILOT-2 (reports/continuous_2/freshness_plan.yaml, written first). A bounded, hand-started measurement of how old the
Vike recorded tape is when it is read. At most 40 requests over its whole life; the daily replay's quota is left untouched.

It is not the scanner: it opens no gate, takes no decision, scores no model and reads no outcome. The shared quota state and the
project download ledger are the campaign's (one account, one budget); everything the pilot receives stays in its own folder.
"""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path

from ..em2.common import SPORTS
from ..ingestion.http import AccessRefused, HTTPStatusError
from ..ingestion.vike import BASE, accounted_client
from ..multi_strategy import holdout_identity as H
from ..multi_strategy.quota import QuotaState
from ..vike_research.client import guard_window
from .book import TokenBook
from .providers.vike import event_of

CAP = 40
SPACING_S = 1.5
FLOOR_AFTER_REPLAY = 134 + 25           # largest replay day observed plus the registered reserve
FLOOR_BEFORE_REPLAY = 300 + 25          # the replay's daily cap plus the reserve
QUIET_HOURS = ((12, 30), (14, 0))       # local time; the replay starts at 13:00
TOPICS = ('election', 'fed', 'bitcoin', 'openai', 'temperature', 'movie', 'ukraine', 'gold')
PER_TOPIC, CHECKED_PER_TOPIC = 6, 2
BINS = (('<=24h', 86_400), ('1-7d', 7 * 86_400), ('7-30d', 30 * 86_400), ('>30d', float('inf')))
LOOKBACK_MS, RECHECK_MS, RECHECK_WAIT_S = 600_000, 60_000, 30
COVERAGE_S = (10, 30, 60)
SPORT_SLUG = re.compile(r'^(nba|nfl|nhl|mlb|mls|epl|ucl|uel|atp|wta|ufc|lol|cs2|csgo|dota2|val|cbb|cfb|wnba|f1|golf|cricket|lal|sea|'
                        r'bun|fl1|ere|tur|ipl|kbo|npb|afl|nrl|rugby|boxing|pga|chess)-|-(vs|beat)-|world-cup|super-bowl|'
                        r'premier-league|champions-league|olympic|playoffs|grand-prix')


class Stop(RuntimeError):
    pass


class Door:
    """Every request of the pilot goes through here: counted before it is sent, floored, paced, and latched on a refusal."""

    def __init__(self, cfg, quota_path: Path, out: Path, *, replay_done_today, transport=None, clock=time.time,
                 campaign_latch: Path | None = None, sleep=time.sleep):
        self.cfg, self.out, self.clock, self.sleep = cfg, Path(out), clock, sleep
        self.quota = QuotaState(quota_path, clock=clock)
        self.replay_done_today, self.campaign_latch = replay_done_today, campaign_latch
        self.ledger, self.latch = self.out / 'requests.jsonl', self.out / 'refused.json'
        self.transport = transport or self._network
        self._last = 0.0

    def used(self) -> int:
        return len([1 for line in self.ledger.read_text().splitlines() if '"sent"' in line]) if self.ledger.exists() else 0

    def floor(self) -> int:
        return FLOOR_AFTER_REPLAY if self.replay_done_today() else FLOOR_BEFORE_REPLAY

    def permit(self) -> None:
        if self.latch.exists():
            raise Stop('a refusal of this pilot is on record')
        if self.campaign_latch is not None and self.campaign_latch.exists():
            raise Stop('the campaign holds a provider refusal')
        if self.used() >= CAP:
            raise Stop(f'the pilot cap of {CAP} requests is reached')
        local = datetime.fromtimestamp(self.clock()).time()
        if QUIET_HOURS[0] <= (local.hour, local.minute) < QUIET_HOURS[1]:
            raise Stop('inside the daily replay time')
        last = self.quota.state.get('last') or {}
        remaining, reset = last.get('remaining'), last.get('reset_epoch')
        if remaining is None:
            raise Stop('no quota observation on record: the shared allowance cannot be verified')
        if reset is not None and self.clock() >= reset:
            return                                   # a new provider day: the first answer reports the real figure
        if remaining - 1 < self.floor():
            raise Stop(f'shared quota {remaining}: one more request would cut into the {self.floor()} kept for the replay')

    def _network(self, path: str, params: dict | None):
        """(status, body, bytes, quota headers, send_ms, recv_ms)."""
        with accounted_client(self.cfg, f'continuous-2 freshness pilot: {path}', 40_000_000, 1.0) as client:
            client.max_retries = 0
            status, body = 200, None
            send = int(self.clock() * 1000)
            try:
                body = client.get_json(f'{BASE}{path}', params)
            except AccessRefused:
                status = 403
            except HTTPStatusError as exc:
                status = exc.response.status_code
            except RuntimeError as exc:
                status = 429 if '429' in str(exc) else 599
            recv = int(self.clock() * 1000)
            return status, body, client.bytes_downloaded, dict(client.last_quota), send, recv

    def _note(self, record: dict) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        with self.ledger.open('a') as f:
            f.write(json.dumps(record, sort_keys=True) + '\n')

    def get(self, label: str, path: str, params: dict | None = None) -> dict:
        params = {k: str(v) for k, v in (params or {}).items()}
        if 'from_ms' in params:
            guard_window(int(params['from_ms']), int(params['to_ms']))
        if path == '/v1/polymarket/orderbook':
            guard_window(int(params['ts']), int(params['ts']) + 1)
        self.permit()
        wait = SPACING_S - (self.clock() - self._last)
        if wait > 0:
            self.sleep(wait)
        n = self.used() + 1
        self._note({'n': n, 'state': 'sent', 'label': label, 'path': path, 'utc': _utc(self.clock())})
        status, body, size, quota, send, recv = self.transport(path, params or None)
        self._last = self.clock()
        self.quota.observe(quota, f'continuous-2 freshness pilot: {label}')
        self._note({'n': n, 'state': 'answered', 'status': status, 'bytes': size, 'send_ms': send, 'recv_ms': recv,
                    'quota_remaining': quota.get('x-vike-quota-remaining')})
        if status != 200:
            if status in (401, 403, 429, 451):
                self.latch.write_text(json.dumps({'status': status, 'utc': _utc(self.clock()), 'label': label}) + '\n')
            raise Stop(f'{label}: HTTP {status}')
        answer = {'label': label, 'path': path, 'params': params, 'send_ms': send, 'recv_ms': recv, 'bytes': size, 'body': body}
        raw = self.out / 'raw'
        raw.mkdir(parents=True, exist_ok=True)
        with gzip.open(raw / f'{n:02d}.json.gz', 'wt') as f:
            json.dump(answer, f)
        return answer


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec='seconds')


# -- sample ----------------------------------------------------------------------------------------------------------------
def time_bin(left_s: float) -> str:
    return next(name for name, limit in BINS if left_s <= limit)


def screen(row: dict, registry: H.ProtectedRegistry, now_s: float) -> str | None:
    tokens = [str(t) for t in row.get('token_ids') or ()]
    end = None if row.get('end_date') is None else int(row['end_date']) / 1000
    if len(tokens) != 2 or tokens[0] == tokens[1]:
        return 'not_two_outcomes'
    if end is None or end <= now_s:
        return 'ended_or_no_end'
    if SPORT_SLUG.search(str(row.get('slug', ''))):
        return 'sport_slug'
    ok, _ = H.classify(registry, condition_id=row['condition_id'], token_ids=tokens, slug=row.get('slug'), scheduled_end=end)
    return None if ok else 'protected'


def select(pages: dict, registry: H.ProtectedRegistry, now_s: float) -> tuple[list, dict]:
    """pages: topic -> listing rows. Deterministic: the same pages at the same instant give the same sample."""
    chosen, taken, refused = [], set(), collections.Counter()
    for topic in TOPICS:
        bins = collections.defaultdict(list)
        for row in pages.get(topic, ()):
            why = screen(row, registry, now_s)
            if why:
                refused[why] += 1
            elif row['condition_id'] not in taken:
                bins[time_bin(int(row['end_date']) / 1000 - now_s)].append(row)
        for rows in bins.values():
            rows.sort(key=lambda r: hashlib.sha256((r['condition_id'] + 'CONTINUOUS-2').encode()).hexdigest())
        picked = []
        while len(picked) < PER_TOPIC and any(bins.values()):
            for name, _ in BINS:
                if bins[name] and len(picked) < PER_TOPIC:
                    row = bins[name].pop(0)
                    if row['condition_id'] not in taken:
                        picked.append(row)
                        taken.add(row['condition_id'])
        chosen += [{'topic': topic, 'cid': r['condition_id'], 'slug': r['slug'], 'end_s': int(r['end_date']) / 1000,
                    'tokens': [str(t) for t in r['token_ids']], 'category': None, 'checked': i < CHECKED_PER_TOPIC}
                   for i, r in enumerate(picked)]
    return chosen, dict(refused)


def apply_category(market: dict, meta_rows: list) -> bool:
    """Record the verified category; False for a sport or esport, which leaves the sample."""
    meta = meta_rows[0] if meta_rows else {}
    name = (meta.get('category') or '').strip().lower()
    tags = {str(t).strip().lower() for t in meta.get('tags') or ()}
    market['category'] = name or 'not_stated'
    return not (name in SPORTS or tags & set(SPORTS))


# -- measurement -----------------------------------------------------------------------------------------------------------
def token_reading(rows: list, recv_ms: int) -> dict:
    """One token's window as read at `recv_ms`, through the scanner's own adapter and book."""
    events = sorted((e for e in (event_of(r, recv_ms) for r in rows) if e is not None), key=lambda e: (e.src_ms, e.seq))
    book, results = TokenBook(), collections.Counter()
    last_book = last_top = None
    seqs, statuses = [], collections.Counter()
    for e in events:
        results[book.apply(e)] += 1
        if e.kind == 'status':
            statuses[e.status] += 1
        if e.kind in ('book', 'delta'):
            seqs.append(e.seq)
            last_top = e.src_ms
        if e.kind == 'book':
            last_book = e.src_ms
    quote, why = book.quote(recv_ms, max_age_ms=LOOKBACK_MS * 2)
    depth = book.depth() if quote is not None else None
    return {'rows': len(rows), 'quote_age_s': None if quote is None else (recv_ms - book.top_ms) / 1000, 'quote_reason': why,
            'last_row_age_s': None if last_top is None else (recv_ms - last_top) / 1000,
            'book_age_s': None if last_book is None else (recv_ms - last_book) / 1000,
            'bid_size': None if depth is None else depth['bid_size'], 'ask_size': None if depth is None else depth['ask_size'],
            'statuses': dict(statuses), 'seq_jumps': sum(1 for a, b in zip(seqs, seqs[1:]) if b - a != 1), 'seq_pairs': max(0, len(seqs) - 1),
            'applied': results['applied'], 'duplicates': results['duplicate'],
            'voided': {k.split(':', 1)[1]: v for k, v in results.items() if k.startswith('voided:')}}


def row_key(r: dict) -> tuple:
    return tuple(r.get(k) for k in ('token_id', 'event_type', 'ts', 'local_ts', 'seq', 'side', 'price', 'size', 'status', 'bids', 'asks'))


def late_rows(first: list, second: list, from_ms: int, to_ms: int, first_recv_ms: int) -> dict:
    """Rows stamped inside [from_ms, to_ms) that only the second answer has: they were not yet readable at the first retrieval."""
    seen = collections.Counter(row_key(r) for r in first if from_ms <= int(r['local_ts']) < to_ms)
    again = collections.Counter(row_key(r) for r in second if from_ms <= int(r['local_ts']) < to_ms)
    new = again - seen
    ages = [(first_recv_ms - int(k[3])) / 1000 for k, n in new.items() for _ in range(n)]
    return {'rows_in_overlap_first': sum(seen.values()), 'late_rows': len(ages), 'vanished_rows': sum((seen - again).values()),
            'max_late_delay_exceeds_s': max(ages, default=None)}


def measure_round(markets: list, first: dict, second: dict | None, complete: bool) -> dict:
    rows = first['body']['events']
    by_token = collections.defaultdict(list)
    for r in rows:
        by_token[str(r['token_id'])].append(r)
    recv = first['recv_ms']
    tokens = {t: token_reading(by_token.get(t, []), recv) for m in markets for t in m['tokens']}
    lag = [int(r['local_ts']) - int(r['ts']) for r in rows if r.get('event_type') in ('book', 'price_change', 'trade') and r.get('ts')]
    newest = max((int(r['local_ts']) for r in rows), default=None)
    out = {'send_ms': first['send_ms'], 'recv_ms': recv, 'request_seconds': (recv - first['send_ms']) / 1000, 'rows': len(rows),
           'bytes': first['bytes'], 'complete': complete, 'tokens': tokens,
           'delay_upper_bound_s': None if newest is None else (recv - newest) / 1000,
           'venue_to_recorder_ms': percentiles(lag)}
    if second is not None:
        to_ms = int(first['params']['to_ms'])
        out['recheck'] = late_rows(rows, second['body']['events'], to_ms - RECHECK_MS, to_ms, recv) | {
            'seconds_after_first': (second['send_ms'] - recv) / 1000, 'complete': not second['body'].get('has_more')}
    return out


def percentiles(values: list, points=(10, 25, 50, 75, 90, 95, 99)) -> dict | None:
    data = sorted(v for v in values if v is not None)
    if not data:
        return None
    out = {'n': len(data)} | {f'p{p}': data[min(len(data) - 1, int(p / 100 * len(data)))] for p in points}
    return out | {'max': data[-1]}


def activity(rows: int) -> str:
    return 'silent (0 rows)' if rows == 0 else 'low (1-60 rows)' if rows <= 60 else 'busy (over 60 rows)'


def coverage(markets: list, rounds: list, keep=lambda m, reading: True) -> dict:
    """Shares over token observations and over markets with both books, silent tokens included."""
    tokens, pairs = [], []
    for r in rounds:
        for m in markets:
            got = [r['tokens'][t] for t in m['tokens']]
            tokens += [g for g in got if keep(m, g)]
            if keep(m, got[0]):
                pairs.append(got)
    current = lambda g, x: g['quote_age_s'] is not None and g['quote_age_s'] <= x
    out = {'token_observations': len(tokens), 'market_observations': len(pairs),
           'quote_age_s': percentiles([g['quote_age_s'] for g in tokens]),
           'book_snapshot_age_s': percentiles([g['book_age_s'] for g in tokens])}
    for x in COVERAGE_S:
        out[f'tokens_within_{x}s'] = sum(current(g, x) for g in tokens) / len(tokens) if tokens else None
        out[f'both_books_within_{x}s'] = sum(all(current(g, x) for g in p) for p in pairs) / len(pairs) if pairs else None
    fresh = [g for g in tokens if current(g, 60) and g['ask_size'] is not None]
    out['tokens_with_verified_depth_within_60s'] = len(fresh) / len(tokens) if tokens else None
    out['best_ask_shares'] = percentiles([g['ask_size'] for g in fresh])
    out['best_bid_shares'] = percentiles([g['bid_size'] for g in fresh])
    out['best_ask_at_least_5_shares'] = sum(g['ask_size'] >= 5 for g in fresh) / len(fresh) if fresh else None
    out['tokens_with_no_row_in_window'] = sum(g['rows'] == 0 for g in tokens) / len(tokens) if tokens else None
    out['tokens_with_rows_but_no_snapshot'] = sum(g['rows'] > 0 and g['book_age_s'] is None for g in tokens) / len(tokens) if tokens else None
    return out


def summarise(markets: list, rounds: list) -> dict:
    """Aggregates only: no token, market or row identifier leaves this function."""
    everything = [g for r in rounds for m in markets for t in m['tokens'] for g in [r['tokens'][t]]]
    total = collections.Counter()
    for g in everything:
        total.update({f'status:{k}': v for k, v in g['statuses'].items()})
        total.update({f'voided:{k}': v for k, v in g['voided'].items()})
        total.update({'duplicates': g['duplicates'], 'seq_jumps': g['seq_jumps'], 'seq_pairs': g['seq_pairs']})
    silent = [g for g in everything if g['rows'] == 0]
    groups = lambda key: sorted({key(m) for m in markets})
    return {
        'markets': len(markets), 'tokens': 2 * len(markets), 'rounds': len(rounds),
        'markets_by_topic': dict(collections.Counter(m['topic'] for m in markets)),
        'markets_by_verified_category': dict(collections.Counter(m['category'] for m in markets if m['category'])),
        'overall': coverage(markets, rounds),
        'verified_category_only': coverage([m for m in markets if m['category']], rounds),
        'by_topic': {k: coverage([m for m in markets if m['topic'] == k], rounds) for k in groups(lambda m: m['topic'])},
        'by_time_left': {k: coverage([m for m in markets if m['bin'] == k], rounds) for k in groups(lambda m: m['bin'])},
        'by_activity': {k: coverage(markets, rounds, lambda m, g, k=k: activity(g['rows']) == k)
                        for k in ('silent (0 rows)', 'low (1-60 rows)', 'busy (over 60 rows)')},
        'integrity': dict(sorted(total.items())),
        'silent_token_observations': {'n': len(silent), 'with_a_status_row': sum(1 for g in silent if g['statuses'])},
        'per_round': [{k: r[k] for k in ('recv_ms', 'request_seconds', 'rows', 'bytes', 'complete', 'delay_upper_bound_s',
                                         'venue_to_recorder_ms') if k in r} | {'recheck': r.get('recheck')} for r in rounds]}
