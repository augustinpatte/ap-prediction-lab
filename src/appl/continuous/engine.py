"""The event-driven core. It is given markets, events and the passage of time, and writes the journal. It makes no request, reads
no wall clock and sees nothing before it is received, so the same input gives the same journal.

Everything received at one instant is applied before anything is decided at that instant: two books delivered together are never
judged half-updated. A candidate needs a current quote on the side it would buy.

Four observation designs run side by side on ONE stream, each with its own accounts:
daily_calendar and daily_window (14:00 UTC), periodic, and continuous (every change).

A candidate is recorded once per (design, model, market, horizon). Its fill is the first verified book STAMPED in
[decision + latency, decision + latency + 60 s], never an earlier one. Positions of the first latency are the accounts; the other
latencies are recorded as sensitivity and open nothing.
"""
from __future__ import annotations

import collections
import heapq
from dataclasses import replace
from datetime import datetime, timezone

from ..em2.economics import ceiling
from ..em1_paper.engine import RATES
from ..vike_research import economics, models as replay_models
from . import accounts, eligibility, frozen, windows
from .book import TokenBook
from .interface import Event
from .journal import Journal

EXEC_WINDOW_MS = 60_000
LATE_MS = 120_000                    # how long after the execution window a late-arriving row may still complete a fill
LOOKBACK_MS = 600_000                # what a polled window reads before an instant, so that it holds a book snapshot
UNREAD = float('inf')                # `read_since` of a token whose rows are not being read (disconnection, gap, restart)
MAX_SPREAD = replay_models.MAX_SPREAD
CLUSTER_WEIGHT = 10.0


class Config:
    def __init__(self, latencies_s=(600, 60), periodic_s=3600, designs=windows.DESIGNS):
        self.latencies_ms = tuple(int(x * 1000) for x in latencies_s)
        self.periodic_s = int(periodic_s)
        self.designs = tuple(designs)

    def record(self) -> dict:
        return {'latencies_ms': list(self.latencies_ms), 'periodic_s': self.periodic_s, 'designs': list(self.designs),
                'exec_window_ms': EXEC_WINDOW_MS, 'group_cap': accounts.GROUP_CAP, 'max_spread': MAX_SPREAD}


def choose_side(ph: float, se: float, rate: float, bid: float, ask: float, b_ask: float | None) -> dict | None:
    """The acquisition rule of economics.signals(actual_books=True) for one observation: the side whose ceiling exceeds its ask by
    the most. Without a second book the mirror only decides that there is something to reject."""
    best = None
    for side, prob, price in (('A', ph, ask), ('B', 1 - ph, b_ask if b_ask is not None else 1 - bid)):
        top = float(ceiling(prob, se, rate))
        if top == top and 0 < price < 1 and price <= top + 1e-12:
            if best is None or top - price > best['edge']:
                best = {'side': side, 'ceiling': top, 'edge': top - price, 'decision_ask': price}
    return best


class Engine:
    def __init__(self, journal: Journal, registry, config: Config | None = None, model_set: frozen.ModelSet | None = None,
                 verify=eligibility.identity):
        self.journal, self.registry, self.config = journal, registry, config or Config()
        self.models = model_set or frozen.ModelSet()
        self.verify = verify
        self.markets: dict = {}                       # cid -> admitted market
        self.tokens: dict = {}                        # token -> (cid, index)
        self.books: dict = {}
        self.clock = 0                                # latest receipt time seen
        self.instants: dict = {}                      # design -> next scheduled look
        self.pending: dict = collections.defaultdict(list)       # token -> orders awaiting their execution book
        self.expiry: list = []
        self.counters: collections.Counter = collections.Counter()
        self.latency_ms: collections.deque = collections.deque(maxlen=100_000)
        self.discovered: dict = {}                    # cid -> refusal reason or None
        self.seen_keys: set = set()
        self.signal_keys: set = set()
        self.cluster_signals: collections.Counter = collections.Counter()
        self.dirty: set = set()                       # markets changed at `clock`, not yet judged
        self.positions: dict = collections.defaultdict(list)
        self.proofs: dict = {}
        self.read_since: dict = {}                    # token -> since when its rows were read without a hole (absent: always)
        self.covered: dict = {}                       # token -> end of the last complete polled window
        self._recover()

    # -- start and restart ----------------------------------------------------------------------------------------------------
    def _recover(self) -> None:
        header = {'kind': 'config', 'config': self.config.record(), 'models': frozen.hashes()}
        if not self.journal.records:
            self.journal.append(header, durable=True)
            return
        first = self.journal.records[0]
        if first.get('config') != header['config'] or first.get('models') != header['models']:
            raise ValueError('this journal was started with other settings or model files: a change needs a new journal')
        open_orders: dict = {}
        for r in self.journal.records[1:]:
            kind = r['kind']
            if kind == 'market':
                self.discovered[r['cid']] = r['refused']
                if r['refused'] is None:
                    self._admit(r['market'])
            elif kind == 'closed':
                self._drop(r['cid'])
            elif kind == 'rescheduled':
                if r['cid'] in self.markets:
                    self.markets[r['cid']].update(end_ts=r['end_ts'], group=r['group'], domain=r['domain'])
            elif kind == 'seen':
                self.seen_keys.add((r['design'], r['model'], r['cid'], r['horizon']))
            elif kind == 'signal':
                self.signal_keys.add((r['design'], r['model'], r['cid'], r['horizon']))
                self.cluster_signals[(r['design'], r['model'], r['event_id'])] += 1
                for latency in self.config.latencies_ms:
                    open_orders[(r['id'], latency)] = r
            elif kind == 'order_result':
                open_orders.pop((r['id'], r['latency_ms']), None)
                for account, position in r.get('positions', {}).items():
                    self.positions[account].append(position)
            elif kind == 'proof':
                self.proofs[r['record']['condition_id']] = r['record']
            elif kind == 'clock':
                self.clock = max(self.clock, r['t'])
            if 't' in r:
                self.clock = max(self.clock, r['t'])
        for (_, latency), signal in open_orders.items():
            self._queue(signal, latency)
        self.read_since = {token: UNREAD for token in self.tokens}      # nothing was read while the process was down
        self.journal.append({'kind': 'restart', 't': self.clock}, durable=True)

    def _admit(self, m: dict) -> None:
        cid = m['cid']
        self.markets[cid] = m
        for i, token in enumerate(m['tokens']):
            self.tokens[token] = (cid, i)
            self.books[token] = TokenBook()

    # -- discovery ------------------------------------------------------------------------------------------------------------
    def discover(self, infos: list, now_ms: int) -> None:
        self.advance(now_ms)
        for cid in sorted(c for c, m in self.markets.items() if m['end_ts'] * 1000 < now_ms - 3_600_000):
            self.close_market(cid, now_ms)
        for info in sorted(infos, key=lambda i: i.cid):
            if info.cid in self.markets and info.end_ts is not None and info.end_ts != self.markets[info.cid]['end_ts']:
                self._reschedule(info, now_ms)
            if info.cid in self.markets or self.discovered.get(info.cid, '') not in ('', 'category_unverified', 'parent_identity_missing'):
                continue
            why = eligibility.refusal(info, self.registry, now_ms, self.verify)
            if info.cid in self.discovered and self.discovered[info.cid] == why:
                continue
            self.discovered[info.cid] = why
            market = None
            if why is None:
                category, _ = eligibility.category_of(info)
                market = {'cid': info.cid, 'tokens': [str(t) for t in info.tokens], 'slug': info.slug, 'end_ts': info.end_ts,
                          'category': category, 'event_id': str(info.event_id), 'start_ts': info.start_ts,
                          'first_seen_ms': info.first_seen_ms or now_ms, 'group': eligibility.group_of(info, category),
                          'domain': frozen.domain_of(category, info.start_ts, info.end_ts),
                          'population': 'replay_like' if category in eligibility.REPLAY_LIKE else 'other'}
                self._admit(market)
            self.journal.append({'kind': 'market', 't': now_ms, 'cid': info.cid, 'refused': why, 'market': market})

    def _reschedule(self, info, now_ms: int) -> None:
        """The scheduled end moved: every window depends on it. A new date that may not be watched closes the market."""
        why = eligibility.refusal(info, self.registry, now_ms, self.verify)
        if why is not None:
            self.discovered[info.cid] = why
            self.close_market(info.cid, now_ms)
            return
        m = self.markets[info.cid]
        m.update(end_ts=info.end_ts, group=eligibility.group_of(info, m['category']),
                 domain=frozen.domain_of(m['category'], m['start_ts'], info.end_ts))
        self.journal.append({'kind': 'rescheduled', 't': now_ms, 'cid': info.cid, 'end_ts': m['end_ts'], 'group': m['group'],
                             'domain': m['domain']})

    def close_market(self, cid: str, now_ms: int) -> None:
        """A closed or resolved market is no longer watched. Orders already recorded run out their window."""
        if self._drop(cid):
            self.journal.append({'kind': 'closed', 't': now_ms, 'cid': cid})

    def _drop(self, cid: str) -> bool:
        m = self.markets.pop(cid, None)
        if m is None:
            return False
        for token in m['tokens']:
            self.tokens.pop(token, None)
            self.books.pop(token, None)
            self.read_since.pop(token, None)
            self.covered.pop(token, None)
        return True

    # -- time -----------------------------------------------------------------------------------------------------------------
    def advance(self, now_ms: int) -> None:
        """Fire every scheduled look that is due, then expire orders. Called before anything received at `now_ms` is applied."""
        if now_ms < self.clock:
            return
        if now_ms > self.clock:
            self._judge()
        first = not self.instants
        for design in self.config.designs:
            if design == 'continuous':
                continue
            due = self.instants.get(design) or windows.next_instant(design, (self.clock or now_ms) - 1, self.config.periodic_s)
            while due <= now_ms:
                if not first or due == now_ms:
                    self._look(design, due)
                due = windows.next_instant(design, due, self.config.periodic_s)
            self.instants[design] = due
        self.clock = now_ms
        while self.expiry and self.expiry[0][0] < now_ms:
            _, _, order = heapq.heappop(self.expiry)
            if not order['done']:
                self._resolve(order, 'no_execution_quote', None, None)

    def tick(self, now_ms: int) -> None:
        """Time passed with nothing received: judge what is waiting and fire what is due."""
        self._judge()
        self.advance(now_ms)

    def _judge(self) -> None:
        dirty, self.dirty = self.dirty, set()
        for cid in sorted(dirty):
            if cid in self.markets:
                self._evaluate('continuous', self.markets[cid], self.clock)

    def disconnect(self, now_ms: int) -> None:
        """Nothing held before a disconnection is current: every book waits for a new row."""
        self.advance(now_ms)
        for token, book in self.books.items():
            book.void('disconnected')
            self.read_since[token] = UNREAD
            self.covered.pop(token, None)
        self.counters['disconnections'] += 1
        self.journal.append({'kind': 'disconnect', 't': now_ms})

    # -- data -----------------------------------------------------------------------------------------------------------------
    def on_event(self, e: Event) -> None:
        self.advance(e.recv_ms)
        self.counters['events_received'] += 1
        book = self.books.get(e.token)
        if book is None:
            self.counters['event_for_unwatched_token'] += 1
            return
        result = book.apply(e)
        self.counters[result] += 1
        if result == 'voided:gap':
            self.read_since[e.token] = UNREAD            # an order waiting for the first book may have missed it
        if result != 'applied':
            return
        if self.read_since.get(e.token) == UNREAD:
            self.read_since[e.token] = e.src_ms
        self.latency_ms.append(max(0, e.recv_ms - e.src_ms))
        for order in list(self.pending.get(e.token, ())):
            if self.read_since.get(e.token, 0) <= order['due']:      # otherwise this may not be the first book: no fill here
                self._try_fill(order, book, e.src_ms)
        if 'continuous' in self.config.designs:
            self.dirty.add(self.tokens[e.token][0])

    # -- polled data ----------------------------------------------------------------------------------------------------------
    def ingest(self, tokens: list, from_ms: int, to_ms: int, events, complete: bool, now_ms: int) -> None:
        """One polled window [from_ms, to_ms), received at `now_ms`. Nothing is carried across an interval that was not read, and
        nothing survives a truncated answer. A window that ends before one already read is history: see fill_from_window."""
        self.advance(now_ms)
        tokens = [t for t in tokens if t in self.books]
        for token in tokens:
            end = self.covered.get(token)
            if end is not None and to_ms < end:
                raise ValueError('an older window may not be applied to the current book')
            if end is None or from_ms > end:
                if self.books[token].top is not None:
                    self.books[token].void('not_read')
                    self.counters['voided:not_read'] += 1
                self.read_since[token] = from_ms
        for e in sorted(events, key=lambda e: (e.src_ms, e.seq)):
            self.on_event(replace(e, recv_ms=self.clock))     # the window is usable once it is whole: one receipt instant
        self._judge()
        for token in tokens:
            if complete:
                self.covered[token] = to_ms
            else:
                self.books[token].void('truncated')
                self.counters['voided:truncated'] += 1
                self.read_since[token] = UNREAD
                self.covered.pop(token, None)

    def due_orders(self, now_ms: int) -> list:
        """Execution windows that have closed and are still waiting. A polled runner reads these within LATE_MS or they expire."""
        return [{'token': token, 'from_ms': o['due'] - LOOKBACK_MS, 'to_ms': o['due'] + EXEC_WINDOW_MS, 'due_ms': o['due']}
                for token in sorted(self.pending) for o in sorted(self.pending[token], key=lambda o: (o['due'], o['latency_ms']))
                if o['due'] + EXEC_WINDOW_MS <= now_ms]

    def fill_from_window(self, token: str, from_ms: int, to_ms: int, events, complete: bool, now_ms: int) -> None:
        """Fill waiting orders from their own window, on a book rebuilt from that window alone (as the daily replay reads it). An
        incomplete or short window decides nothing."""
        self.advance(now_ms)
        book = TokenBook()
        waiting = [o for o in self.pending.get(token, ())
                   if complete and from_ms <= o['due'] - LOOKBACK_MS and to_ms >= o['due'] + EXEC_WINDOW_MS]
        for e in sorted(events, key=lambda e: (e.src_ms, e.seq)):
            if e.token != token or book.apply(e) != 'applied':
                continue
            for order in list(waiting):
                if not order['done']:
                    self._try_fill(order, book, e.src_ms)
        for order in waiting:
            if not order['done']:
                self._resolve(order, 'no_execution_quote', None, None)

    def _look(self, design: str, t_ms: int) -> None:
        for cid in sorted(self.markets):
            self._evaluate(design, self.markets[cid], t_ms)

    def _evaluate(self, design: str, m: dict, t_ms: int) -> None:
        t = t_ms / 1000
        if t >= m['end_ts']:
            return
        born = m['start_ts'] if m['start_ts'] is not None else m['first_seen_ms'] / 1000
        live = []
        for model in frozen.MODELS:
            horizon = windows.horizon_for(design, model, m['end_ts'], t)
            if horizon is not None and (design, model, m['cid'], horizon) not in self.signal_keys:
                live.append((model, horizon))
        if not live:
            return
        if born > t - windows.MIN_AGE_S:
            self.counters['rejected:market_younger_than_one_day'] += 1
            return
        first, why = self.books[m['tokens'][0]].quote(t_ms)
        if first is None:
            self.counters[f'rejected:quote_{why}'] += 1
            return
        bid, ask = first
        p = (bid + ask) / 2
        if ask - bid > MAX_SPREAD + 1e-9 or not economics.VALID[0] <= p <= economics.VALID[1]:
            self.counters['rejected:spread_or_price_range'] += 1
            return
        second, _ = self.books[m['tokens'][1]].quote(t_ms)
        b_ask = None if second is None else second[1]
        rate = RATES[m['category']]
        self.counters['evaluations'] += 1
        for model, horizon in live:
            got = self.models.predict(model, horizon, m['category'], m['domain'], p)
            if got is None:
                self.counters['rejected:model_not_applicable'] += 1
                continue
            ph, se = got
            tag = (design, model, m['cid'], horizon)
            if tag not in self.seen_keys:
                self.seen_keys.add(tag)
                self.journal.append({'kind': 'seen', 't': t_ms, 'design': design, 'model': model, 'cid': m['cid'],
                                     'horizon': horizon, 'event_id': m['event_id'], 'population': m['population'],
                                     'category': m['category']})
            best = choose_side(ph, se, rate, bid, ask, b_ask)
            if best is None:
                continue
            if best['side'] == 'B' and b_ask is None:           # the mirror is not a quote: look again when the book is there
                self.counters['rejected:chosen_side_book_unverified'] += 1
                continue
            earlier = self.cluster_signals[(design, model, m['event_id'])]
            self.cluster_signals[(design, model, m['event_id'])] += 1
            self.signal_keys.add(tag)
            side = 0 if best['side'] == 'A' else 1
            signal = {'kind': 'signal', 'id': f'{design}|{model}|{m["cid"]}|{horizon}', 't': t_ms, 'design': design, 'model': model,
                      'cid': m['cid'], 'horizon': horizon, 'event_id': m['event_id'], 'group': m['group'],
                      'population': m['population'], 'category': m['category'], 'rate': rate, 'token': m['tokens'][side],
                      'p': p, 'bid': bid, 'ask': ask, 'b_ask': b_ask, 'p_model': ph, 'se': se,
                      'cluster_weight': CLUSTER_WEIGHT / (CLUSTER_WEIGHT + earlier), 'end_ts': m['end_ts']} | best
            self.journal.append(signal, durable=True)
            for latency in self.config.latencies_ms:
                self._queue(signal, latency)

    # -- execution ------------------------------------------------------------------------------------------------------------
    def _queue(self, signal: dict, latency_ms: int) -> None:
        order = {'signal': signal, 'latency_ms': latency_ms, 'due': signal['t'] + latency_ms, 'done': False}
        self.pending[signal['token']].append(order)
        heapq.heappush(self.expiry, (order['due'] + EXEC_WINDOW_MS + LATE_MS, f"{signal['id']}|{latency_ms}", order))

    def _try_fill(self, order: dict, book: TokenBook, src_ms: int) -> None:
        if not order['due'] <= src_ms <= order['due'] + EXEC_WINDOW_MS:
            return
        depth = book.depth()
        if depth is None:
            return
        if depth['ask'] > order['signal']['ceiling'] + 1e-12:
            self._resolve(order, 'price_above_ceiling', depth['ask'], depth['ask_size'], src_ms)
        elif depth['ask_size'] < economics.MIN_SHARES:
            self._resolve(order, 'size_below_minimum', depth['ask'], depth['ask_size'], src_ms)
        else:
            self._resolve(order, 'fillable', depth['ask'], depth['ask_size'], src_ms)

    def _resolve(self, order: dict, status: str, price, size, src_ms: int | None = None) -> None:
        order['done'] = True
        signal = order['signal']
        waiting = self.pending.get(signal['token'])
        if waiting and order in waiting:
            waiting.remove(order)
        record = {'kind': 'order_result', 't': self.clock, 'id': signal['id'], 'latency_ms': order['latency_ms'], 'status': status,
                  'price': price, 'size': size, 'book_ms': src_ms, 'positions': {}, 'not_taken': {}}
        if status == 'fillable' and order['latency_ms'] == self.config.latencies_ms[0]:
            offer = {k: signal[k] for k in ('cid', 'side', 'event_id', 'group', 'category', 'rate', 'token', 't', 'design', 'model',
                                            'horizon', 'cluster_weight', 'end_ts')} | {'price': price, 'size': size}
            populations = ['all'] + (['replay_like'] if signal['population'] == 'replay_like' else [])
            for population in populations:
                for arm in accounts.ARMS:
                    name = accounts.key(population, signal['design'], signal['model'], arm)
                    position, why = accounts.acquire(offer, arm, self.positions[name], self.proofs, self.clock / 1000)
                    if position is None:
                        record['not_taken'][name] = why
                    else:
                        record['positions'][name] = position
                        self.positions[name].append(position)
        self.journal.append(record, durable=True)

    # -- settlement and counters ----------------------------------------------------------------------------------------------
    def add_proof(self, record: dict) -> None:
        """A VERIFIED on-chain record only (settlement.py). A provider's answer never reaches this."""
        if record.get('status') != 'verified':
            raise ValueError('only a verified on-chain record settles a position')
        self.proofs[record['condition_id']] = record
        self.journal.append({'kind': 'proof', 't': self.clock, 'record': record}, durable=True)

    def flush_counters(self) -> None:
        self._judge()
        ordered = sorted(self.latency_ms)
        q = lambda f: ordered[min(len(ordered) - 1, int(f * len(ordered)))] if ordered else None
        day = datetime.fromtimestamp(self.clock / 1000, timezone.utc).date().isoformat()
        self.journal.append({'kind': 'counters', 't': self.clock, 'day': day, 'counters': dict(sorted(self.counters.items())),
                             'latency_ms': {'p50': q(.5), 'p95': q(.95), 'max': ordered[-1] if ordered else None},
                             'markets_watched': len(self.markets)}, durable=True)
        self.counters.clear()
        self.latency_ms.clear()

    def open_cids(self) -> dict:
        """cid -> (tokens, end) of every position without a proof."""
        held = {p['cid'] for positions in self.positions.values() for p in positions if p['cid'].lower() not in self.proofs}
        return {r['cid']: (tuple(r['market']['tokens']), r['market']['end_ts']) for r in self.journal.records
                if r['kind'] == 'market' and r['refused'] is None and r['cid'] in held}

