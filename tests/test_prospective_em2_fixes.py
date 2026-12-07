"""Regression tests for the collector defects fixed with the EM2 campaign. Offline, synthetic exchange and clock."""
import json
from pathlib import Path

import pytest

from appl.em1_paper.genuine import QuoteTable, Source
from appl.multi_strategy.strategies import CellStrategy
from appl.prospective import simulation as sim
from appl.prospective.engines import ProspectiveEngines

ROOT = Path(__file__).resolve().parents[1]
T0, HOUR = sim.T0, sim.HOUR


def strategies():
    return {'CAL70-24H': CellStrategy('CAL70-24H', lead_id='L2', horizon='24h', side='B', lo=0.65, hi=0.75, frequency=0.9, se=0.03, k=2.0, n_clusters=100)}


def test_each_cohort_has_its_own_account_and_never_sees_another_cohorts_market(tmp_path):
    life, *_ = sim.simulate(ROOT, tmp_path / 's', strategies(), hours=50)
    try:
        e = life.engines.engines
        assert set(e) == {'CAL70-24H', 'CAL70-24H@secondary', 'CAL70-24H@exploratory'}
        markets = {k: {r[0] for r in v.db.execute('SELECT id FROM markets')} for k, v in e.items()}
        assert sim.cid(7) in markets['CAL70-24H@exploratory'] and sim.cid(7) not in markets['CAL70-24H']
        assert sim.cid(1) in markets['CAL70-24H'] and sim.cid(1) not in markets['CAL70-24H@exploratory']
        for v in e.values():
            cash = dict(v.db.execute('SELECT arm,amount FROM cash').fetchall())
            assert all(a <= 1000.0 + 1e-9 for a in cash.values())
    finally:
        life.kill()


def test_metadata_is_stamped_at_receipt_not_at_request(tmp_path):
    class Slow(sim.SimExchange):
        def list_events(self):
            out = super().list_events()
            self.clock.advance(40.0)
            return out
    clock = sim.SimClock()
    settings = sim.sim_settings(ROOT, tmp_path / 's')
    life = sim.Life(ROOT, settings, strategies(), Slow(clock), clock)
    try:
        asked = clock.now()
        life.collector.refresh_metadata(asked)
        observed = {r[0] for r in life.store.db.execute('SELECT observed FROM latest')}
        assert observed and min(observed) >= asked + 40
    finally:
        life.kill()


def test_a_market_that_becomes_inadmissible_is_disabled_and_stays_out(tmp_path):
    clock = sim.SimClock()
    exchange = sim.SimExchange(clock)
    settings = sim.sim_settings(ROOT, tmp_path / 's')
    life = sim.Life(ROOT, settings, strategies(), exchange, clock)
    try:
        life.collector.refresh_metadata(clock.now())
        pending = lambda: life.store.db.execute("SELECT count(*) FROM tasks WHERE market=? AND status='pending'", (sim.cid(1),)).fetchone()[0]
        assert pending() > 0
        original = exchange.list_events

        def retagged():
            events = original()
            for ev in events:
                if any(m['conditionId'] == sim.cid(1) for m in ev['markets']):
                    ev['tags'] = [{'slug': 'sports'}]
            return events
        exchange.list_events = retagged
        clock.advance(HOUR)
        life.collector.refresh_metadata(clock.now())
        assert pending() == 0
        status = {r[0] for r in life.engines.engines['CAL70-24H'].db.execute('SELECT status FROM schedules WHERE market=?', (sim.cid(1),))}
        assert 'pending' not in status and 'disabled' in status
        exchange.list_events = original
        clock.advance(HOUR)
        life.collector.refresh_metadata(clock.now())
        assert pending() == 0
    finally:
        life.kill()


def test_download_bytes_are_not_counted_twice_after_a_restart(tmp_path):
    class Ledger:
        added = 0

        def add(self, _what, nbytes, _note):
            Ledger.added += nbytes

        def remaining(self, _gb):
            return 1
    clock = sim.SimClock()
    exchange = sim.SimExchange(clock)
    settings = sim.sim_settings(ROOT, tmp_path / 's')

    def life():
        out = sim.Life(ROOT, settings, strategies(), exchange, clock)
        out.collector.ledger = Ledger()
        return out
    a = life()
    a.collector.step()
    total = lambda s: sum(r['bytes'] for r in s.db.execute('SELECT bytes FROM usage'))
    first = total(a.store)
    assert Ledger.added == first > 0
    a.kill()
    clock.advance(5)
    b = life()
    try:
        b.collector.step()
        assert Ledger.added == total(b.store)
    finally:
        b.kill()


def test_no_quote_is_carried_across_a_recording_gap():
    table = QuoteTable(Source('t', 'a' * 64))
    table.rows['x'] = {'condition_id': 'c', 'local_ts': [1000, 9000], 'ts': [1000, 9000], 'bid': [0.4, 0.4], 'ask': [0.41, 0.41],
                       'bid_size': [10.0, 10.0], 'ask_size': [10.0, 10.0]}
    assert table.state_index('x', 5000) == 0
    table.source.gaps_ms = ((3000, 4000),)
    assert table.state_index('x', 2500) == 0            # before the gap
    assert table.state_index('x', 3500) is None         # inside it
    assert table.state_index('x', 5000) is None         # after it, with no new row
    assert table.state_index('x', 9500) == 1            # a new row restores the state


def test_a_provider_tape_row_cannot_enter_the_live_engines(tmp_path):
    settings = sim.sim_settings(ROOT, tmp_path / 's')
    engines = ProspectiveEngines(settings['_state_dir'], strategies(), settings, 'a' * 64)
    try:
        with pytest.raises(ValueError, match='scheduled live task'):
            engines.add_row({'token': '1', 'condition': '0xaa', 'ts_ms': 1, 'local_ts_ms': 1, 'bid': 0.4, 'ask': 0.41, 'bid_size': 1, 'ask_size': 1})
    finally:
        engines.close()
