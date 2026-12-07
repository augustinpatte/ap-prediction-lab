"""End-to-end OFFLINE simulation (synthetic exchange, synthetic chain, simulated clock): scheduling, first-valid-book execution,
accounting, settlement, restart, gaps, quota and refusal. Never evidence about any market."""
import json
import shutil
from pathlib import Path

import pytest

from appl.ingestion.http import AccessRefused
from appl.multi_strategy import settlement as SET
from appl.multi_strategy.strategies import CellStrategy, FavouriteBenchmark
from appl.prospective import gate, registered, report, settle, settings as cfg
from appl.prospective import simulation as sim
from appl.prospective.collector import StopCollector
from appl.prospective.store import Store

ROOT = Path(__file__).resolve().parents[1]
T0, HOUR = sim.T0, sim.HOUR


def strategies():
    return {'CAL70-24H': CellStrategy('CAL70-24H', lead_id='L2', horizon='24h', side='B', lo=0.65, hi=0.75, frequency=0.9, se=0.03, k=2.0, n_clusters=100),
            'B1-FAV-BENCH': FavouriteBenchmark()}


def run(tmp_path, name, **kw):
    life, ex, clock, settings, lives = sim.simulate(ROOT, tmp_path / name, strategies(), **kw)
    return life, ex, clock, settings


def decisions(life, sid='CAL70-24H', arm='S1-P0-T600'):
    return {r[0]: json.loads(r[1]) for r in life.engines.engines[sid].db.execute('SELECT id,payload FROM decisions WHERE arm=?', (arm,))}


def executions(life, sid='CAL70-24H'):
    return {r[0]: json.loads(r[1]) for r in life.engines.engines[sid].db.execute('SELECT id,payload FROM executions')}


@pytest.fixture(scope='module')
def baseline(tmp_path_factory):
    tmp = tmp_path_factory.mktemp('baseline')
    life, ex, clock, settings = run(tmp, 'state')
    yield life, ex, clock, settings, tmp
    life.kill()


# --------------------------------------------------------------------------------------------------------- scheduling
def test_decisions_fall_at_end_minus_horizon_of_the_end_known_then_and_use_a_recent_book(baseline):
    life = baseline[0]
    d = decisions(life)
    assert d, 'no decision journaled'
    for ident, row in d.items():
        market = ident.split(':')[1]
        end = json.loads(life.engines.engines['CAL70-24H'].db.execute('SELECT metadata FROM markets WHERE id=?', (market,)).fetchone()[0])['end']
        assert row['decision_ts'] == end - 86400 and row['horizon'] == '24h'
        if row['reason'] != 'missing_or_invalid_decision_book':
            assert all(0 <= age <= 60 for age in row['decision_book_age_seconds'].values()), 'a stale or future book fed a decision'
    assert not any(sim.cid(i) in {k.split(':')[1] for k in d} for i in (6, 8, 10)), 'an excluded market was decided'
    assert sum(1 for r in d.values() if r['accepted']) >= 5


def test_every_fill_uses_the_first_valid_recorded_book_in_its_window(baseline):
    life = baseline[0]
    table = life.engines.table
    fills = 0
    every = {**decisions(life), **decisions(life, arm='TARGET50-T600')}
    for ident, e in executions(life).items():
        if not e.get('executed'):
            continue
        fills += 1
        d = every[ident]
        token, t0 = d['token_id'], d['earliest_exec_ts']
        i = table.first_valid_index(token, int(t0 * 1000), int((t0 + 60) * 1000))
        assert e['observation_id'] == f"{token}:{table.rows[token]['local_ts'][i]}", 'fill did not use the first valid book in the window'
        assert t0 <= e['execution_observed_ts'] <= t0 + 60
        assert e['book_age_seconds'] == 0 and e['execution_observed_ts'] >= d['decision_ts'] + 600
    assert fills >= 5


def test_the_registered_portfolios_exist_per_strategy_and_never_force_deployment(baseline):
    life = baseline[0]
    for sid, e in life.engines.engines.items():
        cash = dict(e.db.execute('SELECT arm,amount FROM cash').fetchall())
        assert set(cash) == {'S1-P0-T600', 'TARGET50-T600'}
        committed = {a: sum(json.loads(r[0])['total_acquisition_cost'] for r in e.db.execute('SELECT payload FROM positions WHERE arm=?', (a,))) for a in cash}
        for a in cash:
            assert cash[a] + committed[a] == pytest.approx(1000.) and cash[a] >= 0
        assert committed['TARGET50-T600'] <= 500.0 + 1e-6
    b1 = life.engines.engines['B1-FAV-BENCH'].db.execute('SELECT count(*) FROM positions').fetchone()[0]
    assert b1 == 2                                  # one favourite market, two arms; the rule did not fire elsewhere


def test_end_date_change_is_versioned_and_reschedules_the_decision(baseline):
    life = baseline[0]
    versions = life.store.db.execute('SELECT observed,end_ts FROM market_versions WHERE market=? ORDER BY observed', (sim.cid(9),)).fetchall()
    assert len(versions) == 2 and versions[0]['end_ts'] == T0 + 43 * HOUR and versions[1]['end_ts'] == T0 + 46 * HOUR and versions[1]['observed'] > versions[0]['observed']
    d = decisions(life)[f'S1-P0-T600:{sim.cid(9)}:24h']
    assert d['decision_ts'] == T0 + 46 * HOUR - 86400
    superseded = life.store.db.execute("SELECT count(*) FROM tasks WHERE market=? AND status='superseded' AND reason='scheduled_end_changed'", (sim.cid(9),)).fetchone()[0]
    assert superseded >= 1


def test_the_sealed_holdout_exclusions_are_applied_before_any_poll(baseline):
    life = baseline[0]
    for i in (6, 8, 10):
        assert life.store.db.execute('SELECT count(*) FROM tasks WHERE market=?', (sim.cid(i),)).fetchone()[0] == 0
    assert life.store.db.execute("SELECT count(*) FROM observations WHERE token IN (?,?)", tuple(sim.toks(8))).fetchone()[0] == 0


def test_weather_is_a_separate_lower_priority_cohort(baseline):
    life = baseline[0]
    tiers = {r['market']: r['tier'] for r in life.store.db.execute('SELECT DISTINCT market,tier FROM tasks')}
    assert tiers[sim.cid(7)] == 2 and tiers[sim.cid(1)] == 0


# --------------------------------------------------------------------------------------------------------------- restart
def digest_state(life):
    return {'journals': life.engines.digest(), 'cash': life.engines.balances(), 'rows': life.engines.row_count,
            'tasks': life.store.task_counts(), 'obs': life.store.db.execute('SELECT count(*) FROM observations').fetchone()[0]}


def test_kill_and_restart_between_tasks_reproduces_the_uninterrupted_run_exactly(baseline, tmp_path):
    life0 = baseline[0]
    life, *_ = sim.simulate(ROOT, tmp_path / 'killed', strategies(), kills=(5 * HOUR + 7, 12 * HOUR + 605, 13 * HOUR + 3, 37 * HOUR, 75 * HOUR + 11))
    try:
        assert digest_state(life) == digest_state(life0)
    finally:
        life.kill()


def test_restart_does_not_reset_balances_or_duplicate_decisions(baseline, tmp_path):
    life0 = baseline[0]
    before = life0.engines.balances()
    assert any(v != 1000. for arms in before.values() for v in arms.values())
    life2 = sim.Life(ROOT, baseline[3], strategies(), baseline[1], baseline[2])          # a brand new process over the same files
    try:
        assert life2.engines.balances() == before
        life2.collector.step()
        assert life2.engines.digest() == life0.engines.digest()
        counts = life2.store.db.execute('SELECT count(*), count(DISTINCT key) FROM tasks').fetchone()
        assert counts[0] == counts[1]
    finally:
        life2.kill()
        life0.store = Store(baseline[3]['_state_dir'])         # the module fixture closes it later


def test_downtime_over_a_decision_and_an_execution_window_is_a_recorded_gap_and_nothing_is_invented(baseline, tmp_path):
    life, ex, clock, settings, lives = sim.simulate(ROOT, tmp_path / 'down', strategies(), kills=(12 * HOUR + 120,), downtime=1800.)
    try:
        assert life.gap is not None or life.store.db.execute("SELECT count(*) FROM gaps WHERE reason='collector_not_running'").fetchone()[0] == 1
        gap = life.store.db.execute("SELECT start_ts,end_ts FROM gaps WHERE reason='collector_not_running'").fetchone()
        assert gap['end_ts'] - gap['start_ts'] >= 1800
        missed = life.store.db.execute("SELECT kind,reason FROM tasks WHERE status='missed'").fetchall()
        assert any(r['kind'] == 'exec' and r['reason'] == 'collection_gap:collector_not_running' for r in missed)
        first = f'S1-P0-T600:{sim.cid(1)}:24h'                  # decided at T0+12h, before the stop; its fill window fell inside the gap
        assert decisions(life)[first]['accepted'] is True
        e = executions(life)[first]
        assert e['executed'] is False and e['reason'] == 'no_valid_post_latency_book'
        assert not life.engines.engines['CAL70-24H'].db.execute('SELECT 1 FROM positions WHERE id=?', (first,)).fetchone()
        later = executions(life)[f'S1-P0-T600:{sim.cid(3)}:24h']  # markets after the gap are unaffected
        assert later['executed'] is True
    finally:
        life.kill()


def test_a_decision_missed_in_a_gap_is_journaled_as_a_rejection_not_filled_from_an_old_book(baseline, tmp_path):
    life, *_ = sim.simulate(ROOT, tmp_path / 'down2', strategies(), kills=(11 * HOUR + 3500,), downtime=3000.)
    try:
        d = decisions(life)[f'S1-P0-T600:{sim.cid(1)}:24h']
        # the engine's generic no-observation code (it labels "no books" as not accepting); the task row below carries the true cause
        assert d['accepted'] is False and d['reason'] in ('missing_or_invalid_decision_book', 'market_not_accepting_orders')
        assert life.store.db.execute("SELECT status,reason FROM tasks WHERE key LIKE ?", (f'd:{sim.cid(1)}:24h:%',)).fetchone()['reason'].startswith('collection_gap:')
    finally:
        life.kill()


# ------------------------------------------------------------------------------------------------------ interruptions
def test_network_outage_is_detected_recorded_and_recovered_and_no_stale_quote_is_filled(baseline, tmp_path):
    out = (T0 + 12 * HOUR + 30, T0 + 12 * HOUR + 2400)            # covers the first decision, its fill window and the recovery probes
    life, *_ = sim.simulate(ROOT, tmp_path / 'net', strategies(), outages=(out,))
    try:
        gaps = life.store.db.execute("SELECT start_ts,end_ts FROM gaps WHERE reason='network_interrupted'").fetchall()
        assert len(gaps) == 1 and gaps[0]['start_ts'] >= out[0] and out[1] <= gaps[0]['end_ts'] <= out[1] + 400
        first = f'S1-P0-T600:{sim.cid(1)}:24h'
        e = executions(life).get(first)
        assert e is not None and e['executed'] is False and e['reason'] == 'no_valid_post_latency_book'
        assert executions(life)[f'S1-P0-T600:{sim.cid(4)}:24h']['executed'] is True      # collection resumed by itself
        assert life.store.get('stopped') is None
    finally:
        life.kill()


def test_quota_sheds_exploratory_then_secondary_first_and_stops_at_the_hard_cap(tmp_path):
    life, *_ = sim.simulate(ROOT, tmp_path / 'q', strategies(), override={'quota': {'max_requests_per_day': 400, 'shed_tier2_at_fraction': .2, 'shed_tier1_at_fraction': .6}})
    try:
        shed = life.store.db.execute("SELECT tier,reason,count(*) n FROM tasks WHERE status='shed' GROUP BY tier,reason").fetchall()
        assert shed and all(r['reason'].startswith('quota_') for r in shed)
        assert not any(r['tier'] == 0 and r['reason'] in ('quota_shed_exploratory', 'quota_shed_secondary') for r in shed)   # primary is never shed by the soft limits
        assert min(r['tier'] for r in shed) >= 0 and any(r['tier'] == 2 for r in shed)
    finally:
        life.kill()
    life2, *_ = sim.simulate(ROOT, tmp_path / 'q2', strategies(), override={'quota': {'max_requests_per_day': 20}, 'reliability': {'clock_resample_seconds': 10 ** 9}})
    try:
        assert life2.store.db.execute("SELECT count(*) FROM tasks WHERE reason='quota_hard_cap'").fetchone()[0] > 0
        assert all(r['requests'] <= 20 + 2 for r in life2.store.db.execute('SELECT requests FROM usage'))          # the cap binds on every UTC day
    finally:
        life2.kill()


def test_a_skewed_server_clock_blocks_recording_until_it_is_fixed(tmp_path):
    life, ex, clock, settings, _ = sim.simulate(ROOT, tmp_path / 'clk', strategies(), hours=12.3, server_skew=30.)
    try:
        assert life.store.db.execute("SELECT count(*) FROM gaps WHERE reason='clock_offset_too_large'").fetchone()[0] == 1
        assert life.store.db.execute('SELECT count(*) FROM observations').fetchone()[0] == 0
        assert any(r['reason'] == 'clock_untrusted' for r in life.store.db.execute("SELECT reason FROM quality"))
        ex.server_skew = 0.
        life.run(clock.now() + 2 * HOUR)
        assert life.store.db.execute("SELECT end_ts FROM gaps WHERE reason='clock_offset_too_large'").fetchone()['end_ts'] is not None
        assert life.store.db.execute('SELECT count(*) FROM observations').fetchone()[0] > 0
    finally:
        life.kill()


def test_a_wall_clock_jump_is_recorded_as_a_gap(tmp_path):
    clock = sim.SimClock()
    ex = sim.SimExchange(clock)
    settings = sim.sim_settings(ROOT, tmp_path / 'jump')
    life = sim.Life(ROOT, settings, strategies(), ex, clock)
    try:
        life.run(T0 + 600)
        clock.jump_wall(120.)
        life.collector.step()
        assert life.store.db.execute("SELECT count(*) FROM gaps WHERE reason='wall_clock_jump'").fetchone()[0] == 1
    finally:
        life.kill()


def test_a_provider_refusal_stops_everything_latches_and_is_never_retried(tmp_path):
    calls = {'n': 0}
    def hook(exchange, real):
        def fetch(token):
            calls['n'] += 1
            if calls['n'] > 3:
                raise AccessRefused('HTTP 403 for https://example.invalid. Not retried, not bypassed.')
            return real(token)
        return fetch
    clock = sim.SimClock()
    ex = sim.SimExchange(clock)
    ex.fetch_book = hook(ex, ex.fetch_book)
    settings = sim.sim_settings(ROOT, tmp_path / 'refused')
    life = sim.Life(ROOT, settings, strategies(), ex, clock)
    try:
        with pytest.raises(StopCollector):
            life.run(T0 + 40 * HOUR)
        n = calls['n']
        assert (tmp_path / 'refused' / 'refused.json').exists() and life.collector.stopped == 'provider_refusal'
        life.collector.stopped = None
        with pytest.raises(StopCollector):
            life.run(T0 + 41 * HOUR)               # even a deliberately restarted loop in the same process does not get past the first request quietly
        assert calls['n'] <= n + 1
        with pytest.raises(gate.CollectionRefused, match='refusal'):
            gate.require_open(ROOT, settings)
    finally:
        life.kill()


# ----------------------------------------------------------------------------------------------------------- settlement
def settle_all(life, now):
    winners = {sim.cid(i): (0 if i in (1, 3) else 1) for i in range(1, 12)}
    available = {i: T0 + 90 * HOUR + i * 100 for i in range(1, 12)}
    chain = sim.SimChain(winners, available)
    cache = SET.ProofCache(life.store.dir / 'proof_cache.jsonl')
    rep = settle.settle(life.engines, cache, vike_get=chain.vike, rpc=chain, latest_block=900_000, permit=lambda r: (True, ''), now=now)
    return rep, cache, chain


def test_settlement_verifies_caches_and_credits_cash_once(baseline):
    life = baseline[0]
    e = life.engines.engines['CAL70-24H']
    arms = dict(e.db.execute('SELECT arm,amount FROM cash').fetchall())
    open_before = e.db.execute('SELECT count(*) FROM positions WHERE settled=0').fetchone()[0]
    assert open_before > 0
    rep, cache, chain = settle_all(life, T0 + 120 * HOUR)
    assert rep['verified'] == rep['conditions_considered'] > 0 and rep['stopped'] is None
    assert e.db.execute('SELECT count(*) FROM positions WHERE settled=0').fetchone()[0] == 0
    cash = dict(e.db.execute('SELECT arm,amount FROM cash').fetchall())
    pnl = sum(json.loads(r[0])['realized_pnl'] for r in e.db.execute('SELECT payload FROM settlements'))
    assert sum(cash.values()) - 2000. == pytest.approx(pnl)
    calls = len(chain.calls)
    rep2, _, chain2 = settle_all(life, T0 + 121 * HOUR)
    assert rep2['conditions_considered'] == 0 and calls > 0                      # nothing left to ask about; proofs stay cached
    assert len((life.store.dir / 'proof_cache.jsonl').read_text().splitlines()) == rep['verified']
    assert any(arms[a] != cash[a] for a in arms)                                  # settlement moved cash


def test_report_is_descriptive_and_matches_the_databases(baseline):
    life, ex, clock, settings, tmp = baseline
    settle_all(life, T0 + 120 * HOUR) if life.engines.engines['CAL70-24H'].db.execute('SELECT count(*) FROM positions WHERE settled=0').fetchone()[0] else None
    cache = SET.ProofCache(life.store.dir / 'proof_cache.jsonl')
    rep = report.build(ROOT, settings, life.store, life.engines, cache, T0 + 121 * HOUR)
    text = json.dumps({k: v for k, v in rep.items() if k != '_ledgers'}, default=str)
    assert 'p_value' not in text and 'significan' in rep['label']
    cal = rep['portfolios']['CAL70-24H']['arms']['S1-P0-T600']
    e = life.engines.engines['CAL70-24H']
    pnl = sum(json.loads(r[0])['realized_pnl'] for r in e.db.execute("SELECT s.payload FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm='S1-P0-T600'"))
    assert cal['summary']['net_realized_pnl'] == pytest.approx(pnl)
    assert cal['summary']['settled_positions'] == cal['summary']['acquisitions'] > 0
    assert set(cal['by_category']) <= {'politics', 'tech', 'economy', 'geopolitics', 'weather'} and sum(c['acquisitions'] for c in cal['by_category'].values()) == cal['summary']['acquisitions']
    assert cal['over_time'] and cal['over_time'][-1]['realized'] == pytest.approx(pnl)
    assert cal['by_event_group']['clusters_settled'] >= 1
    assert rep['collection']['tasks'] and rep['collection']['usage_by_day']
    entry = report.dashboard_entry(settings, life.engines, rep['_ledgers'], life.store.latest_markets())
    assert entry['inventory']['totals']['REFERENCE']['acquisitions'] > 0 and entry['ledger']


def test_a_ledger_basis_rebuild_never_resolves_an_execution_window_that_is_still_open(baseline, tmp_path):
    """Regression: build_ledger replayed to infinity, so a live run would have booked 'no valid book' for a window that had not closed."""
    life, ex, clock, settings, _ = baseline
    open_key = f'S1-P0-T600:{sim.cid(1)}:24h'
    d = decisions(life)[open_key]
    frontier = d['earliest_exec_ts'] + 5                         # the window [t0, t0+60] is still open at this instant
    from appl.multi_strategy import ledger
    markets = life.store.latest_markets()
    cache = SET.ProofCache(tmp_path / 'p.jsonl')
    led, _info = ledger.build_ledger(life.engines.dir / 'CAL70-24H__first_row_in_window.db', tmp_path / 'ledger.db', markets, life.engines.table, ('S1-P0-T600', 'TARGET50-T600'), cache,
                                     {m['id']: m['tokens'] for m in markets}, until=frontier)
    try:
        done = {r[0] for r in led.db.execute('SELECT id FROM executions')}
        assert open_key in done                                  # the first valid book (recorded at t0 + 0.15 s) is known by then ...
        later = f'S1-P0-T600:{sim.cid(4)}:24h'
        assert later not in done                                 # ... but a window that opens later is untouched
    finally:
        led.close()


# --------------------------------------------------------------------------------------------------------- registration
def test_the_registered_frozen_strategies_load_unchanged_priority_first():
    s = cfg.load(ROOT)
    loaded = registered.load(ROOT, s)
    assert list(loaded)[:2] == ['EM1', 'CAL60-30D'] and len(loaded) == 9
    assert loaded['EM1'].horizons == ('30d', '14d', '7d', '72h', '24h', '6h', '1h')
    assert loaded['CAL60-30D'].horizons == ('30d',)


def test_all_nine_registered_strategies_run_unchanged_through_the_same_pipeline(tmp_path):
    """SYNTHETIC prices: proves the real frozen EM1, CAL, FAV, C5 and benchmark objects run in the collector, not that they work."""
    real = registered.load(ROOT, cfg.load(ROOT))
    life, *_ = sim.simulate(ROOT, tmp_path / 'all', real, hours=50)
    try:
        assert set(life.engines.engines) == {sid + c for sid in real for c in ('', '@secondary', '@exploratory')} and len(real) == 9
        em1 = decisions(life, 'EM1')
        horizons = {k.rsplit(':', 1)[1] for k in em1}
        assert {'24h', '6h', '1h'} <= horizons
        assert all(r['strategy_config_hash'] if r.get('strategy_invoked') else True for r in em1.values())
        assert all(e.db.execute('SELECT count(*) FROM decisions').fetchone()[0] > 0 for sid, e in life.engines.engines.items() if sid in ('EM1', 'CAL70-24H', 'CAL70-6H'))
        for sid, e in life.engines.engines.items():
            cash = dict(e.db.execute('SELECT arm,amount FROM cash').fetchall())
            committed = {a: sum(json.loads(r[0])['total_acquisition_cost'] for r in e.db.execute('SELECT payload FROM positions WHERE arm=?', (a,))) for a in cash}
            assert all(cash[a] + committed[a] == pytest.approx(1000.) for a in cash), sid
        h = {sid: s.config_hash for sid, s in real.items()}
        assert h['EM1'] == real['EM1'].config_hash and len(set(h.values())) == 9
    finally:
        life.kill()


# ---------------------------------------------------------------------------------- the real client and fetcher, mock transport
def mock_provider(exchange, refuse_books_after=None):
    import httpx
    calls = {'book': 0, 'paths': []}

    def handler(request):
        calls['paths'].append(request.url.path)
        if request.url.path == '/time':
            return httpx.Response(200, json=int(exchange.clock.now()))
        if request.url.path == '/events/keyset':
            tag = request.url.params.get('tag_slug')
            return httpx.Response(200, json={'events': [e for e in exchange.list_events() if tag in {t['slug'] for t in e['tags']}], 'next_cursor': None})
        if request.url.path == '/book':
            calls['book'] += 1
            if refuse_books_after is not None and calls['book'] > refuse_books_after:
                return httpx.Response(403, json={'error': 'blocked'})
            return httpx.Response(200, json=exchange.fetch_book(request.url.params['token_id']).raw)
        return httpx.Response(404)
    return httpx.MockTransport(handler), calls


def test_the_real_read_only_client_and_fetcher_drive_the_collector_over_a_mock_provider(tmp_path):
    from appl.ingestion.http import ReadOnlyClient
    from appl.prospective.fetcher import RestFetcher
    clock = sim.SimClock()
    ex = sim.SimExchange(clock)
    transport, calls = mock_provider(ex)
    client = ReadOnlyClient(requests_per_second=10 ** 6, max_retries=0, transport=transport)
    settings = sim.sim_settings(ROOT, tmp_path / 'real_client')
    store = Store(settings['_state_dir'])
    from appl.prospective.engines import ProspectiveEngines
    from appl.prospective.collector import Collector
    engines = ProspectiveEngines(settings['_state_dir'], strategies(), settings, 'a' * 64)
    collector = Collector(ROOT, settings, store, engines, RestFetcher(client, clock, settings), clock, authorization=sim.AUTHORIZATION, registry=sim.protected_registry())
    try:
        collector.start()
        while clock.now() < T0 + 16 * HOUR:
            wake = collector.step()
            clock.sleep(min(max(wake - clock.now(), .05), 300.))
        assert calls['book'] >= 10 and '/events/keyset' in calls['paths'] and '/time' in calls['paths']
        assert set(calls['paths']) <= {'/time', '/events/keyset', '/book'}                      # only allowlisted read endpoints were ever requested
        assert client.requests_made == len(calls['paths']) and client.bytes_downloaded > 0
        assert store.db.execute('SELECT count(*) FROM observations').fetchone()[0] >= 10
        assert any(json.loads(r[0]).get('accepted') for r in engines.engines['CAL70-24H'].db.execute('SELECT payload FROM decisions'))
        total = store.db.execute('SELECT SUM(bytes), SUM(requests) FROM usage').fetchone()
        assert total[0] > 0 and total[1] >= client.requests_made - 1             # every request the client made is accounted (bytes and count)
    finally:
        engines.close()
        store.close()
        client.close()


def test_a_403_from_the_real_client_stops_the_real_fetcher_and_latches(tmp_path):
    from appl.ingestion.http import ReadOnlyClient
    from appl.prospective.engines import ProspectiveEngines
    from appl.prospective.collector import Collector
    from appl.prospective.fetcher import RestFetcher
    clock = sim.SimClock()
    ex = sim.SimExchange(clock)
    transport, calls = mock_provider(ex, refuse_books_after=2)
    client = ReadOnlyClient(requests_per_second=10 ** 6, max_retries=0, transport=transport)
    settings = sim.sim_settings(ROOT, tmp_path / 'real_403')
    store = Store(settings['_state_dir'])
    engines = ProspectiveEngines(settings['_state_dir'], strategies(), settings, 'a' * 64)
    collector = Collector(ROOT, settings, store, engines, RestFetcher(client, clock, settings), clock, authorization=sim.AUTHORIZATION, registry=sim.protected_registry())
    try:
        collector.start()
        with pytest.raises(StopCollector):
            while clock.now() < T0 + 40 * HOUR:
                wake = collector.step()
                clock.sleep(min(max(wake - clock.now(), .05), 300.))
        assert calls['book'] == 3 and (tmp_path / 'real_403' / 'refused.json').exists()          # the refused request was the last one
    finally:
        engines.close(); store.close(); client.close()


def test_the_existing_dashboard_picks_up_the_prospective_run(baseline, tmp_path):
    from appl.multi_strategy import dashboard, dashboard_data
    life, ex, clock, settings, _ = baseline
    cache = SET.ProofCache(life.store.dir / 'proof_cache.jsonl')
    rep = report.build(ROOT, settings, life.store, life.engines, cache, T0 + 121 * HOUR)
    entry = report.dashboard_entry(settings, life.engines, rep['_ledgers'], life.store.latest_markets())
    root = tmp_path / 'root'
    (root / 'data/prospective/snap1').mkdir(parents=True)
    (root / 'data/prospective/snap1/dashboard_experiment.json').write_text(json.dumps(entry, default=str))
    exps = dashboard_data.experiments(root, 'RECORDED')
    assert [e['id'] for e in exps] == ['PROSPECTIVE-SNAPSHOTS-1']
    html = dashboard.render({'experiments': exps, 'meta': {}, 'portfolios': [], 'strategies': {}})
    assert 'PROSPECTIVE-SNAPSHOTS-1' in html and 'Hypothetical' in html
