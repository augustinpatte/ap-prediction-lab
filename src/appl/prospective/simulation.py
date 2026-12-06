"""OFFLINE end-to-end simulation of the prospective system. Everything here is SYNTHETIC: invented markets, invented prices, an
invented chain. It proves that scheduling, first-valid-book execution, accounting, settlement, restart and gap handling work. It is
never evidence about any market and must never be reported as a research result.

The synthetic exchange speaks the same JSON shapes as the provider (validated by the real appl.em1_paper.public.validate_book),
and the collector runs unchanged against it with a simulated clock. No socket is ever opened.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

from appl.em1_paper.settlement import CTF, USDC_E, binary_position_id
from appl.multi_strategy import holdout_identity as H
from appl.multi_strategy import settlement as S
from appl.prospective import settings as cfg
from appl.prospective.collector import Clock, Collector, Fetched, TransientFetchError
from appl.prospective.engines import ProspectiveEngines
from appl.prospective.store import Store

T0 = 1_800_000_000          # simulated start, after the sealed holdout window
HOUR = 3600


def cid(i):
    return '0x' + f'{i:02x}' * 32


def toks(i):
    return [binary_position_id(cid(i), k, USDC_E) for k in (1, 2)]


class SimClock(Clock):
    def __init__(self, start=T0):
        self.t, self.base = float(start), float(start)
        self.wall_offset = 0.
    def now(self):
        return self.t + self.wall_offset
    def mono(self):
        return self.t - self.base
    def sleep(self, seconds):
        self.t += max(0., seconds)
    def advance(self, seconds):
        self.t += seconds
    def jump_wall(self, seconds):
        self.wall_offset += seconds


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat()


def default_markets(t0=T0):
    """(spec rows). `mid` is the first-outcome quote centre; `tags` drive the selector; `end` the scheduled end."""
    def m(i, event, tags, end, mid, slug=None, series=None, token_ok=True):
        return {'i': i, 'event': event, 'tags': tags, 'end': end, 'mid': mid, 'slug': slug or f'sim-market-{i}-name-x', 'series': series, 'token_ok': token_ok}
    return [
        m(1, 'E1', ['politics'], t0 + 36 * HOUR, .30), m(2, 'E2', ['tech', 'ai'], t0 + 37 * HOUR, .30), m(3, 'E3', ['economy'], t0 + 38 * HOUR, .30),
        m(4, 'E4', ['geopolitics'], t0 + 39 * HOUR, .30),
        m(5, 'E5', ['economy'], t0 + 80 * HOUR, .93),                       # favourite, reaches the 72h horizon
        m(6, 'E6', ['sports', 'nfl'], t0 + 40 * HOUR, .30),                 # excluded category
        m(7, 'E7', ['weather'], t0 + 41 * HOUR, .30),                       # exploratory cohort
        m(8, 'E8', ['politics'], t0 + 42 * HOUR, .30, slug='protected-series-alpha-x-1'),   # related to a protected event: excluded
        m(9, 'E9', ['politics'], t0 + 43 * HOUR, .30),                      # end date moves later during the run
        m(10, 'E10', ['politics'], t0 + 44 * HOUR, .30, token_ok=False),    # unsupported token mapping: excluded
    ]


def protected_registry():
    reg = H.ProtectedRegistry()
    reg.families.add(H.slug_family('protected-series-alpha-x-1'))
    reg.events.add('999')
    return reg


class SimExchange:
    """Provider stand-in. Prices depend only on simulated time, so a re-run is bit-identical."""
    def __init__(self, clock, markets=None, outages=(), end_changes=(), server_skew=0., latency=.15):
        self.clock, self.markets = clock, markets or default_markets()
        self.outages, self.end_changes, self.server_skew, self.latency = list(outages), list(end_changes), server_skew, latency
        self.requests = 0
        self.token_of = {}
        for m in self.markets:
            for k, t in enumerate(toks(m['i']) if m['token_ok'] else [str(10 ** 20 + 2 * m['i']), str(10 ** 20 + 2 * m['i'] + 1)]):
                self.token_of[t] = (m, k)

    def _down(self):
        return any(a <= self.clock.t < b for a, b in self.outages)

    def _end(self, m):
        e = m['end']
        for at, i, new in self.end_changes:
            if m['i'] == i and self.clock.t >= at:
                e = new
        return e

    def quotes(self, m, t):
        wiggle = int((t // 1800) % 3) - 1                       # -1, 0, 1 cents, changes every half hour
        bid_a = round(m['mid'] - .005 + .01 * wiggle * (1 if m['mid'] < .5 else 0), 2)
        return bid_a, round(bid_a + .01, 2)

    def fetch_book(self, token) -> Fetched:
        self.requests += 1
        ws, ms = self.clock.now(), self.clock.mono()
        if self._down():
            self.clock.advance(self.latency)
            raise TransientFetchError('sim: connection refused')
        m, k = self.token_of[token]
        self.clock.advance(self.latency)
        we, me = self.clock.now(), self.clock.mono()
        bid_a, ask_a = self.quotes(m, ws)
        bid, ask = (bid_a, ask_a) if k == 0 else (round(1 - ask_a, 2), round(1 - bid_a, 2))
        cond = cid(m['i'])
        raw = {'asset_id': token, 'market': cond, 'timestamp': str(int((we - .05) * 1000)), 'hash': hashlib.sha256(f'{token}{we}'.encode()).hexdigest()[:16],
               'tick_size': '0.01', 'min_order_size': '5',
               'bids': [{'price': f'{bid:.2f}', 'size': '600'}, {'price': f'{round(bid - .01, 2):.2f}', 'size': '900'}],
               'asks': [{'price': f'{ask:.2f}', 'size': '600'}, {'price': f'{round(ask + .01, 2):.2f}', 'size': '900'}]}
        return Fetched(raw, ws, we, ms, me, len(json.dumps(raw)))

    def server_time(self):
        if self._down():
            raise TransientFetchError('sim: connection refused')
        self.requests += 1
        return self.clock.now() + self.server_skew

    def take_usage(self):
        return 1, 250_000          # SYNTHETIC listing cost

    def list_events(self):
        if self._down():
            raise TransientFetchError('sim: connection refused')
        self.requests += 1
        events = {}
        for m in self.markets:
            toks_ = toks(m['i']) if m['token_ok'] else [str(10 ** 20 + 2 * m['i']), str(10 ** 20 + 2 * m['i'] + 1)]
            raw = {'conditionId': cid(m['i']), 'clobTokenIds': json.dumps(toks_), 'outcomes': json.dumps(['Yes', 'No']), 'endDate': iso(self._end(m)),
                   'restricted': False, 'active': True, 'closed': False, 'acceptingOrders': True, 'enableOrderBook': True,
                   'question': f"Synthetic question {m['i']}?", 'slug': m['slug'], 'description': f"Synthetic rule text for market {m['i']}.",
                   'resolutionSource': 'https://example.invalid/source' if m['i'] % 2 else ''}
            ev = events.setdefault(m['event'], {'id': m['event'].lstrip('E') or '0', 'restricted': False, 'seriesSlug': m['series'] or f"series-{m['event']}",
                                                'tags': [{'slug': t} for t in m['tags']], 'markets': []})
            ev['markets'].append(raw)
        return list(events.values())


class SimChain:
    """Resolution logs and block times chosen per condition (SYNTHETIC), in the provider and RPC shapes the real verifier expects."""
    def __init__(self, winners, available):
        self.winners, self.available, self.calls = winners, available, []
        self.block_of = {cid(i): 100 + 1000 * k for k, i in enumerate(sorted(available))}

    @staticmethod
    def _log(c, a, b, block):
        words = [2, 64, 2, a, b]
        return {'address': CTF, 'topics': [S.TOPIC, c, '0x' + '00' * 32, '0x' + '22' * 32], 'data': '0x' + ''.join(x.to_bytes(32, 'big').hex() for x in words),
                'blockNumber': hex(block), 'removed': False, 'transactionHash': '0x' + c[2:10], 'logIndex': '0x0'}

    def vike(self, path):
        c = path.rsplit('/', 1)[1]
        if c not in self.block_of:
            return []
        return [{'condition_id': c, 'resolved_block': self.block_of[c], 'resolved_ts_ms': int(self.available[int(c[2:4], 16)] - 254) * 1000, 'market_known': True,
                 'token_ids': [], 'outcomes': [], 'payouts': None, 'winning_index': None, 'winning_outcome': '', 'winning_token_id': '', 'slug': '', 'question': ''}]

    def call(self, method, params=None):
        self.calls.append(method)
        if method == 'eth_getLogs':
            c = params[0]['topics'][1]
            return [self._log(c, *((1, 0) if self.winners[c] == 0 else (0, 1)), self.block_of[c])]
        if method == 'eth_getTransactionReceipt':
            c = '0x' + params[0][2:10] * 8
            return {'status': '0x1', 'logs': [self._log(c, *((1, 0) if self.winners[c] == 0 else (0, 1)), self.block_of[c])]}
        if method == 'eth_getBlockByNumber':
            number = int(params[0], 16)
            for c, block in self.block_of.items():
                if number in (block, block + S.CONFIRMATIONS - 1):
                    return {'timestamp': hex(int(self.available[int(c[2:4], 16)] - (254 if number == block else 0)))}
        raise AssertionError(method)


AUTHORIZATION = {'permission_record_sha256': 'SYNTHETIC-SIMULATION', 'registration_hash': 'SYNTHETIC-SIMULATION'}


def sim_settings(root, state_dir, override=None) -> dict:
    s = cfg.load(root)
    for section, values in (override or {}).items():
        s[section] = dict(s[section], **values)
    s['_state_dir'] = Path(state_dir)
    s['reliability'] = dict(dict(s['reliability'], heartbeat_seconds=300, restart_gap_seconds=900), **(override or {}).get('reliability', {}))
    s['observation'] = dict(dict(s['observation'], metadata_refresh_seconds=6 * HOUR), **(override or {}).get('observation', {}))
    return s


class Life:
    """One process lifetime: open everything from disk, run, then close without any graceful extra save (a kill)."""
    def __init__(self, root, settings, strategies, exchange, clock):
        self.store = Store(settings['_state_dir'])
        self.engines = ProspectiveEngines(settings['_state_dir'], strategies, settings, hashlib.sha256(b'SYNTHETIC-SIMULATION').hexdigest())
        self.collector = Collector(root, settings, self.store, self.engines, exchange, clock, authorization=AUTHORIZATION, registry=protected_registry())
        self.gap = self.collector.start()

    def run(self, stop_at, max_sleep=300.):
        c = self.collector
        steps = 0
        while c.clock.now() < stop_at and c.stopped is None:
            wake = c.step()
            steps += 1
            c.clock.sleep(min(max(wake - c.clock.now(), .05), max_sleep, max(stop_at - c.clock.now(), 0.)))
        self.store.save('heartbeat', c.clock.now())
        return steps

    def kill(self):
        self.engines.close()
        self.store.close()


def simulate(root, state_dir, strategies, *, hours=84, kills=(), downtime=0., outages=(), end_changes=((T0 + 1 * HOUR, 9, T0 + 46 * HOUR),), markets=None,
             override=None, server_skew=0., fetch_hook=None):
    """Run the collector for `hours` simulated hours. At each time in `kills` the process is killed and restarted after `downtime` seconds."""
    clock = SimClock()
    exchange = SimExchange(clock, markets, outages=outages, end_changes=end_changes, server_skew=server_skew)
    if fetch_hook:
        exchange.fetch_book = fetch_hook(exchange, exchange.fetch_book)
    settings = sim_settings(root, state_dir, override)
    life = Life(root, settings, strategies, exchange, clock)
    end = T0 + hours * HOUR
    lives = 1
    for k in sorted(kills):
        life.run(T0 + k)
        life.kill()
        clock.advance(downtime)
        life = Life(root, settings, strategies, exchange, clock)
        lives += 1
    life.run(end)
    return life, exchange, clock, settings, lives
