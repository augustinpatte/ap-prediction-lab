"""Genuine frozen-model replay over a recorded quote archive.

Pipeline (nothing here supplies a decision, a side, a price ceiling or an acceptance flag):

  market admission -> scheduled decision -> reference observation -> frozen EM1 prediction -> uncertainty margin
  -> A/B eligibility -> execution scheduling -> first valid post-latency recorded book -> size-limited simulation
  -> persistent portfolio accounting -> (separately, later) outcome settlement -> reporting

Every decision comes from Engine.evaluate, which loads the frozen bundle and computes p_hat, se, the price
ceiling and eligibility itself. This module only supplies point-in-time inputs taken from the archive:
for the decision, the last row received at or before the decision time; for the fill, the FIRST row received
inside [decision + latency, decision + latency + 60 s]. Later rows are never substituted.

Modes (kept separate on purpose):
  * engineering replay of supplied decisions -> replay.py, labelled L2/L3 engineering, never EM1 evidence
  * genuine EM1 model replay                 -> this module, evidence label from the caller's contract
  * exploratory modified-input replay        -> any change to reference or horizons needs a new configuration id
"""
from __future__ import annotations

import bisect
import hashlib
import heapq
import json
import math
from dataclasses import dataclass, field

from appl.em1_paper.engine import HORIZONS, Engine, arm_latency
from appl.em1_paper.l3 import l3_errors

CONFIGURATION_R1 = 'EM1-R1-RECORDED-MIDPOINT'
EXEC_WINDOW_SECONDS = 60
PROTOCOL = 'RECORDED-TOP-OF-BOOK'
L1_SCHEMA = ('token_id', 'condition_id', 'ts', 'local_ts', 'bid', 'ask', 'bid_size', 'ask_size')


@dataclass
class Source:
    """Provenance of one recorded dataset; bound into every book that comes from it."""
    dataset_id: str
    sha256: str
    schema: tuple = L1_SCHEMA
    provider: str = ''
    gaps_ms: tuple = ()          # provider-listed spans with no data from any market, as (start_ms, end_ms)

    def as_dict(self):
        return {'dataset_id': self.dataset_id, 'sha256': self.sha256, 'schema': list(self.schema), 'provider': self.provider}


@dataclass
class QuoteTable:
    """Per-token change-only top-of-book rows, sorted by recorder receipt time."""
    source: Source
    rows: dict = field(default_factory=dict)       # token -> dict of parallel lists

    @classmethod
    def from_frame(cls, frame, source):
        """`frame` columns follow the Vike l1_quotes schema. Prices and sizes are converted to float once."""
        table = cls(source)
        for token, group in frame.sort(['token_id', 'local_ts', 'ts']).group_by('token_id', maintain_order=True):
            token = token[0] if isinstance(token, tuple) else token
            table.rows[token] = {
                'condition_id': group['condition_id'][0].lower(),
                'local_ts': group['local_ts'].to_list(), 'ts': group['ts'].to_list(),
                'bid': [float(x) for x in group['bid'].to_list()], 'ask': [float(x) for x in group['ask'].to_list()],
                'bid_size': [float(x) for x in group['bid_size'].to_list()],
                'ask_size': [float(x) for x in group['ask_size'].to_list()]}
        return table

    def span(self, token):
        r = self.rows.get(token)
        return (r['local_ts'][0], r['local_ts'][-1]) if r and r['local_ts'] else None

    def state_index(self, token, at_ms):
        """Index of the last row received at or before `at_ms` (the state in force), or None.

        When the token carries a `coverage` span (start_ms, end_ms) of contiguous recorded days, a state exists only if the
        instant and the row both lie inside it: past the end of the data a missing row means "not recorded", never
        "unchanged"."""
        r = self.rows.get(token)
        if not r:
            return None
        i = bisect.bisect_right(r['local_ts'], at_ms) - 1
        if i < 0:
            return None
        cover = r.get('coverage')
        if cover and not (cover[0] <= at_ms < cover[1] and r['local_ts'][i] >= cover[0]):
            return None
        # A recording gap between the row and the instant means the book may have changed unseen: no state exists.
        if any(a <= at_ms and b > r['local_ts'][i] for a, b in self.source.gaps_ms):
            return None
        return i

    def first_valid_index(self, token, lo_ms, hi_ms):
        """First valid row with lo_ms <= local_ts <= hi_ms. Invalid rows inside the window are skipped."""
        r = self.rows.get(token)
        if not r:
            return None
        i = bisect.bisect_left(r['local_ts'], lo_ms)
        while i < len(r['local_ts']) and r['local_ts'][i] <= hi_ms:
            if self._valid(r, i):
                return i
            i += 1
        return None

    @staticmethod
    def _valid(r, i):
        vals = (r['bid'][i], r['ask'][i], r['bid_size'][i], r['ask_size'][i])
        return all(math.isfinite(v) for v in vals) and 0 < vals[0] < vals[1] < 1 and vals[2] > 0 and vals[3] > 0

    def book(self, token, i, market_id, replay_clock):
        """Build an L3 book from row i and refuse to return one the strict contract rejects."""
        r = self.rows[token]
        if not self._valid(r, i):
            return None, ['row is not a valid two-sided quote']
        local_ms = r['local_ts'][i]
        gap = any(a <= local_ms <= b for a, b in self.source.gaps_ms)
        book = {'verified': True, 'protocol': PROTOCOL, 'condition_id': r['condition_id'], 'token_id': token,
                'source': self.source.as_dict(), 'ts_ms': r['ts'][i], 'local_ts_ms': local_ms,
                'received_at': local_ms / 1000., 'receipt_semantics': 'recorder_receipt_time',
                'depth_provenance': 'archive_top_of_book_row', 'reconstruction_status': 'derived_by_provider',
                'gap_status': 'gap_detected' if gap else 'no_gap_detected',
                'acceptance_evidence': {'basis': 'two_sided_quote_in_archive', 'inference': True},
                'bids': [[r['bid'][i], r['bid_size'][i]]], 'asks': [[r['ask'][i], r['ask_size'][i]]],
                'book_id': f'{token}:{local_ms}'}
        errors = l3_errors(book, market_id=market_id, token_id=token, expected_side_token=token, replay_clock=replay_clock)
        return (None, errors) if errors else (book, [])


def candidate_manifest(markets, table, horizons=HORIZONS, day_bounds_ms=None):
    """Outcome-blind inventory of potential decisions. Reads only quote timestamps, never prices."""
    out = []
    for m in markets:
        a, b = m['tokens']
        spans = (table.span(a), table.span(b))
        for h, seconds in horizons.items():
            due = float(m['end']) - seconds
            row = {'market': m['id'], 'horizon': h, 'due': due, 'category': m['category'],
                   'tokens': [a, b], 'end': m['end'], 'has_both_tokens': all(spans)}
            if all(spans):
                admitted = max(spans[0][0], spans[1][0]) / 1000.
                row['admitted_at'] = admitted
                row['data_covers_decision'] = admitted <= due <= min(spans[0][1], spans[1][1]) / 1000.
                row['exec_windows'] = {str(lat): [due + lat, due + lat + EXEC_WINDOW_SECONDS] for lat in (300, 600)}
                last = min(spans[0][1], spans[1][1]) / 1000.
                row['data_covers_execution'] = {k: v[1] <= last for k, v in row['exec_windows'].items()}
            else:
                row['data_covers_decision'] = False
            out.append(row)
    return out


class Replay:
    """Resumable event processor over the persistent engine database.

    All state lives in the engine's tables, so a crash or a stop loses nothing: `step` rebuilds its queue from
    pending schedules and from accepted decisions that have no execution row yet, then processes every event
    whose time is at or before `until`. Repeating a step is harmless because evaluation and execution are
    idempotent in the engine.
    """

    def __init__(self, engine, markets, table, horizons=None, exec_mode='first_row_in_window', configuration=CONFIGURATION_R1,
                 settlements=None, window=None):
        # `settlements` ({condition_id: verified proof record}) is used ONLY by the post-outcome accounting replay
        # (appl.multi_strategy.ledger). Each record is merged into the chronological event stream at its historical
        # availability time so released capital is usable by later acquisitions. It never changes which decisions exist.
        self.settlements = {k.lower(): v for k, v in (settlements or {}).items()}
        self.settle_stats = {'applied': 0, 'opened_after_availability': 0, 'without_availability_time': 0}
        self.configuration = configuration
        if exec_mode not in ('first_row_in_window', 'state_in_force'):
            raise ValueError('unknown execution observation mode')
        self.exec_mode = exec_mode
        self.engine, self.table = engine, table
        self.markets = {m['id']: m for m in markets}
        self.horizons = set(horizons or HORIZONS)
        self.window = window          # optional (start_s, end_s) decision cohort; decisions due outside it are never evaluated
        self.counts = {'markets': len(markets), 'scheduled': 0, 'no_data': 0, 'admitted': 0,
                       'books_rejected_by_contract': {}}
        self.processed = 0

    def admit_all(self):
        for m in sorted(self.markets.values(), key=lambda x: x['id']):
            a, b = m['tokens']
            spans = (self.table.span(a), self.table.span(b))
            if not all(spans):
                self.counts['no_data'] += 1
                continue
            admitted_at = max(spans[0][0], spans[1][0]) / 1000.
            self.engine.admit({k: m[k] for k in ('id', 'event_id', 'end', 'category', 'tokens', 'outcomes', 'related_event') if k in m}, admitted_at)
            self.counts['admitted'] += 1
            self.counts['scheduled'] += len(self.horizons)

    def _contract(self, token, index, market_id, clock):
        book, errors = self.table.book(token, index, market_id, clock)
        if errors:
            reasons = self.counts['books_rejected_by_contract']
            reasons[errors[0]] = reasons.get(errors[0], 0) + 1
        return book

    def _exec_event(self, row):
        """When this accepted decision gets its first valid row (or is known to have none)."""
        token, t0 = row['token_id'], row['earliest_exec_ts']
        if self.exec_mode == 'state_in_force':
            # EXPLORATORY sensitivity, not the pre-registered primary: the quote state in force at decision + latency.
            # In a change-only archive "no row in the window" means "nothing changed", so this is the true book at t0.
            j = self.table.state_index(token, int(t0 * 1000))
            ident = f"{row['arm']}:{row['market']}:{row['horizon']}"
            if j is None or not self.table._valid(self.table.rows[token], j):
                return (t0 + EXEC_WINDOW_SECONDS + 1, 1, ident, 'miss', None)
            return (t0, 1, ident, 'exec', j)
        i = self.table.first_valid_index(token, int(t0 * 1000), int((t0 + EXEC_WINDOW_SECONDS) * 1000))
        ident = f"{row['arm']}:{row['market']}:{row['horizon']}"
        if i is None:
            return (t0 + EXEC_WINDOW_SECONDS + 1, 1, ident, 'miss', None)
        return (self.table.rows[token]['local_ts'][i] / 1000., 1, ident, 'exec', i)

    def _queue(self):
        db, heap = self.engine.db, []
        for r in db.execute("SELECT market,horizon,due FROM schedules WHERE status='pending'"):
            if r['market'] in self.markets and r['horizon'] in self.horizons and r['due'] > 0:
                if self.window and not self.window[0] <= r['due'] < self.window[1]:
                    continue
                heap.append((r['due'], 0, f"{r['market']}:{r['horizon']}", 'eval', None))
        done = {r[0] for r in db.execute('SELECT id FROM executions')}
        for r in db.execute('SELECT id,payload FROM decisions'):
            row = json.loads(r['payload'])
            if row.get('accepted') and r['id'] not in done and row['market'] in self.markets:
                heap.append(self._exec_event(row))
        for cid, rec in sorted(self.settlements.items()):
            t = rec.get('historical_available_at')
            if cid not in self.markets or rec.get('status') != 'verified':
                continue
            if t is None:
                self.settle_stats['without_availability_time'] += 1   # no supportable release time: the position stays committed
                continue
            heap.append((float(t), 2, f'settle:{cid}', 'settle', rec))   # priority 2: after an acquisition at the same instant (conservative)
        heapq.heapify(heap)
        return heap

    def _apply_settlement(self, cid, rec, at_acquisition=False):
        applied = 0
        for r in self.engine.db.execute('SELECT id FROM positions WHERE market=? AND settled=0', (cid,)).fetchall():
            if self.engine.settle_onchain(r['id'], rec['proof']):
                applied += 1
        self.settle_stats['applied'] += applied
        if at_acquisition:
            self.settle_stats['opened_after_availability'] += applied
        return applied

    def step(self, until=math.inf):
        engine, table = self.engine, self.table
        heap = self._queue()
        n = 0
        while heap and heap[0][0] <= until:
            ts, _, ident, kind, index = heapq.heappop(heap)
            n += 1
            if kind == 'eval':
                market_id, h = ident.rsplit(':', 1)
                m, due = self.markets[market_id], ts
                books = {}
                for side, token in zip(('A', 'B'), m['tokens']):
                    i = table.state_index(token, int(due * 1000))
                    if i is not None:
                        book = self._contract(token, i, market_id, due)
                        if book:
                            books[side] = book
                reference = None
                if 'A' in books:
                    mid = (books['A']['bids'][0][0] + books['A']['asks'][0][0]) / 2
                    reference = {'value': mid, 'source': 'archive l1 first-outcome midpoint in force at decision time',
                                 'convention': 'midpoint_diagnostic', 'timestamp': books['A']['received_at'],
                                 'received_at': books['A']['received_at']}
                rows = engine.evaluate(market_id, h, due, reference, books, len(books) == 2, diagnostic=True,
                                       configuration=self.configuration)
                for row in rows:
                    if row.get('accepted'):
                        heapq.heappush(heap, self._exec_event(row))
            elif kind == 'settle':
                self._apply_settlement(ident.split(':', 1)[1], index)
            elif kind == 'exec':
                market_id = ident.split(':')[1]
                token = engine.db.execute('SELECT payload FROM decisions WHERE id=?', (ident,)).fetchone()
                token = json.loads(token[0])['token_id']
                book = self._contract(token, index, market_id, ts)
                if book is not None and self.exec_mode == 'state_in_force':
                    book = dict(book, observation_mode='state_in_force', book_id=f"{token}:{int(ts * 1000)}:state")
                if book is None:
                    engine.attempt(ident, 'invalid', None, ts + EXEC_WINDOW_SECONDS + 1, True,
                                   processed_at=ts + EXEC_WINDOW_SECONDS + 1)
                else:
                    observed = ts if self.exec_mode == 'state_in_force' else book['received_at']
                    engine.attempt(ident, book['book_id'], book, observed, True, processed_at=observed)
                    late = self.settlements.get(market_id.lower())
                    if late and late.get('status') == 'verified' and late.get('historical_available_at') is not None and late['historical_available_at'] <= observed:
                        self._apply_settlement(market_id, late, at_acquisition=True)
            else:
                engine.attempt(ident, 'none', None, ts, True, processed_at=ts)
        self.processed += n
        return n


def run(markets, table, bundle, *, arms, initial_capital=1000., db_path=':memory:', max_decision_age=86400,
        horizons=None, exec_mode='first_row_in_window', strategy=None, configuration=CONFIGURATION_R1, window=None, context_provider=None):
    """Run the genuine frozen-model replay to completion. Returns (engine, counts); the caller closes the engine.

    markets: dicts with id, event_id, end (epoch s), category, tokens [A, B], outcomes.
    No outcome is read or needed here.
    """
    engine = Engine(db_path, bundle, arms=arms, initial_capital=initial_capital, decision_book_max_age=max_decision_age,
                    research_mode=True, execution_book_max_age=max_decision_age if exec_mode == 'state_in_force' else 60,
                    strategy=strategy, context_provider=context_provider)
    replay = Replay(engine, markets, table, horizons, exec_mode, configuration, window=window)
    replay.admit_all()
    replay.step()
    return engine, replay.counts


def journal_digest(engine):
    """sha256 of the decision and execution journal, taken BEFORE any outcome is read."""
    rows = [list(r) for r in engine.db.execute('SELECT id,payload FROM decisions ORDER BY id')]
    rows += [list(r) for r in engine.db.execute('SELECT id,payload FROM executions ORDER BY id')]
    return hashlib.sha256(json.dumps(rows, sort_keys=True).encode()).hexdigest()


def funnel(engine, counts, arm):
    """Counts for the execution-quality funnel of one arm, from the persisted journal."""
    decisions = [json.loads(r[0]) for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,))]
    execs = {r[0]: json.loads(r[1]) for r in engine.db.execute('SELECT e.id,e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?', (arm,))}
    reasons = {}
    for d in decisions:
        reasons[d['reason']] = reasons.get(d['reason'], 0) + 1
    invoked = [d for d in decisions if 'p_hat' in d]
    side_a = sum(1 for d in invoked for c in d['candidates'] if c['side'] == 'A' and c['eligible'] and c['spread_eligible'])
    side_b = sum(1 for d in invoked for c in d['candidates'] if c['side'] == 'B' and c['eligible'] and c['spread_eligible'])
    accepted = [d for d in decisions if d.get('accepted')]
    attempts = [execs[f"{d['arm']}:{d['market']}:{d['horizon']}"] for d in accepted
                if f"{d['arm']}:{d['market']}:{d['horizon']}" in execs]
    exec_reasons = {}
    for e in attempts:
        exec_reasons[e.get('reason')] = exec_reasons.get(e.get('reason'), 0) + 1
    return {'arm': arm, 'scheduled_horizons': counts['scheduled'], 'decisions_recorded': len(decisions),
            'decision_reasons': reasons, 'model_invocations': len(invoked),
            'eligible_side_A': side_a, 'eligible_side_B': side_b, 'eligible_signals': len(accepted),
            'execution_attempts': len(attempts), 'execution_reasons': exec_reasons,
            'valid_first_quotes': sum(1 for e in attempts if e.get('observation_id')),
            'simulated_acquisitions': sum(1 for e in attempts if e.get('executed'))}
