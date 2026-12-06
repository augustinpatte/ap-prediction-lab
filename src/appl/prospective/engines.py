"""Glue between the observation store and the EXISTING paper engine. No second trading engine exists.

For every registered strategy there is one engine database (appl.em1_paper.engine.Engine) holding that strategy's own independent
paper portfolios: the reference portfolio (S1-P0-T600) and TARGET50 (T600), each starting at the registered capital. Decisions come
only from Engine.evaluate, fills only from Engine.attempt, both driven by appl.em1_paper.genuine.Replay over an in-memory QuoteTable
built from the recorded snapshots. Replay is resumable and idempotent, so a restart replays nothing twice.

Rules enforced here by construction:
  * a decision sees the last recorded book at or before its instant and the engine refuses it if older than max_book_age;
  * a fill uses the FIRST valid recorded book received in [decision + latency, decision + latency + 60 s] (the registered rule);
  * Replay never advances past `frontier`, the earliest instant whose observation task is still unresolved, so a decision is never
    evaluated before the observation that feeds it had its chance, and a missed observation becomes a journaled rejection.
"""
from __future__ import annotations

import json
from pathlib import Path

from appl.em1_paper import genuine
from appl.em1_paper.engine import Engine
from appl.em1_paper.genuine import QuoteTable, Source


class ProspectiveEngines:
    def __init__(self, state_dir, strategies: dict, settings: dict, source_sha256: str):
        self.dir = Path(state_dir) / 'engines'
        self.dir.mkdir(parents=True, exist_ok=True)
        self.settings = settings
        self.strategies = dict(strategies)
        o = settings['observation']
        self.table = QuoteTable(Source(f"prospective-scheduled-snapshots:{settings['run_id']}", source_sha256,
                                       provider='Polymarket public CLOB /book (permission recorded in the access gate)'))
        self.engines = {}
        for sid, strat in self.strategies.items():
            self.engines[sid] = Engine(self.dir / f'{sid}__first_row_in_window.db', None,   # same file naming as the experiments, so the existing inventory and dashboard read it
                                       arms=tuple(settings['portfolios']['arms']),
                                       initial_capital=float(settings['portfolios']['initial_capital']),
                                       decision_book_max_age=o['max_book_age_seconds'], execution_book_max_age=o['max_book_age_seconds'],
                                       research_mode=True, strategy=strat)
        self.row_count = 0

    def close(self):
        for e in self.engines.values():
            e.close()

    # ---- observations ----------------------------------------------------------------------------------------------------
    def add_row(self, row: dict):
        """Append one recorded top-of-book row. Rows arrive in receipt order; an out-of-order row is refused."""
        t = self.table.rows.setdefault(row['token'], {'condition_id': row['condition'].lower(), 'local_ts': [], 'ts': [], 'bid': [], 'ask': [],
                                                      'bid_size': [], 'ask_size': []})
        if t['local_ts'] and row['local_ts_ms'] < t['local_ts'][-1]:
            raise ValueError('observation rows must be appended in receipt order')
        for key, value in (('local_ts', row['local_ts_ms']), ('ts', row['ts_ms']), ('bid', float(row['bid'])), ('ask', float(row['ask'])),
                           ('bid_size', float(row['bid_size'])), ('ask_size', float(row['ask_size']))):
            t[key].append(value)
        self.row_count += 1

    def load(self, store):
        rows = sorted(store.iter_observations(), key=lambda r: (r['token'], r['local_ts_ms'], r['obs_id']))
        for r in rows:
            self.add_row(r)

    # ---- markets ---------------------------------------------------------------------------------------------------------------
    def admit(self, market: dict, observed: float) -> list[str]:
        """Admit or version a market in every engine. Returns identity-conflict messages (the market is then left as first admitted)."""
        problems = []
        for sid, e in self.engines.items():
            try:
                e.admit(market, observed)
            except ValueError as exc:
                problems.append(f'{sid}: {exc}')
        return problems

    def reconcile(self, store) -> int:
        """After a crash between the store write and the engine write: admit anything the engines do not hold identically."""
        fixed = 0
        for row in store.db.execute('SELECT market,observed,record FROM latest'):
            market = json.loads(row['record'])['market']
            for e in self.engines.values():
                have = e.db.execute('SELECT metadata FROM markets WHERE id=?', (row['market'],)).fetchone()
                if have is None or json.loads(have[0]) != market:
                    if not self.admit_one(e, market, row['observed']):
                        continue
                    fixed += 1
        return fixed

    @staticmethod
    def admit_one(engine, market, observed) -> bool:
        try:
            engine.admit(market, observed)
            return True
        except ValueError:
            return False

    # ---- advance --------------------------------------------------------------------------------------------------------------------
    def advance(self, markets: list[dict], until: float) -> dict:
        by_id = {m['id']: m for m in markets}
        processed = {}
        for sid, strat in self.strategies.items():
            replay = genuine.Replay(self.engines[sid], list(by_id.values()), self.table, horizons=list(strat.horizons), exec_mode='first_row_in_window',
                                    configuration=f'{sid}:{strat.config_hash[:12]}:PROSPECTIVE-R1')
            processed[sid] = replay.step(until)
        return processed

    def exec_windows(self) -> dict:
        """Distinct (token, window start) pairs that need execution polling: accepted decisions without an execution row."""
        out = {}
        for sid, e in self.engines.items():
            done = {r[0] for r in e.db.execute('SELECT id FROM executions')}
            for r in e.db.execute('SELECT id,payload FROM decisions'):
                d = json.loads(r['payload'])
                if d.get('accepted') and r['id'] not in done:
                    key = (d['token_id'], float(d['earliest_exec_ts']))
                    out.setdefault(key, {'market': d['market'], 'horizon': d['horizon'], 'strategies': set()})['strategies'].add(sid)
        return out

    def digest(self) -> dict:
        return {sid: genuine.journal_digest(e) for sid, e in sorted(self.engines.items())}

    def balances(self) -> dict:
        return {sid: {r[0]: r[1] for r in e.db.execute('SELECT arm,amount FROM cash ORDER BY arm')} for sid, e in sorted(self.engines.items())}
