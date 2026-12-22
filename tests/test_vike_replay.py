"""The delayed replay end to end, offline: snapshot before the instant, replay after it, never twice, settlement only on chain
evidence, separate accounts, restarts, quota stops, year boundary and the registered evaluation points. No network."""
from __future__ import annotations

import contextlib
import hashlib
import json
from datetime import date, datetime, timedelta, timezone

import polars as pl
import pytest

import appl.ingestion.rpc as rpc_module
from appl.ingestion.http import AccessRefused
from appl.multi_strategy import holdout_identity as H
from appl.vike_research import client as C
from appl.vike_research import (binding, culture, dataset, economics, preflight, quotes, replay, replay_eval, replay_status, rules, sample,
                                store, weather)
from test_settlement_v2 import Chain, cid_of, tokens_of

DAY = 86_400
T = sample.decision_ts(date(2026, 12, 8))
MONTHS = sample.MONTHS


def description(day: date, station='TEST', unit='Celsius', name='Test Intl Airport', extra=''):
    return (f"This market will resolve to the temperature range that contains the highest temperature reported at {name} ({station}) "
            f"on {day.day} {rules.SHORT_MONTHS[day.month - 1]} '{day.year % 100:02d}.\n\nEach market in this event states its range in "
            f"whole degrees {unit}. A value ending in exactly half is rounded up.{extra}\n\nSource:\n"
            f'https://aviationweather.gov/api/data/metar?ids={station}&format=raw&date={day + timedelta(days=1)}T02:00:00Z&hours=30')


PINNED = {'testville': {'station': 'TEST', 'unit': 'c', 'template_sha256': rules.parse(description(date(2026, 12, 9)))['template_sha256']}}


def temperature_market(day: date, index: int = 3):
    cid = cid_of(2, base=day.toordinal(), arity=11, index=index)
    return {'condition_id': cid, 'slug': f'highest-temperature-in-testville-on-{MONTHS[day.month - 1]}-{day.day}-{day.year}-10c',
            'token_ids': tokens_of(cid), 'end_date': (sample.decision_ts(day) - 7200) * 1000, 'neg_risk': 1, 'tick_size': 0.01}


def culture_market(day: date):
    cid = cid_of(2, base=900_000 + day.toordinal(), arity=3, index=0)
    return {'condition_id': cid, 'slug': f'will-the-film-gross-more-{day.toordinal()}', 'token_ids': tokens_of(cid),
            'end_date': sample.decision_ts(day) * 1000 + 3_600_000, 'neg_risk': 1, 'tick_size': 0.01}


class World:
    """What the fake provider knows: listings by observation date, descriptions, books around each instant."""

    def __init__(self, days, **books):
        self.days, self.calls = days, []
        self.second_book = books.get('second_book', True)
        self.ask_b = books.get('ask_b', 0.91)
        self.describe = books.get('describe', description)
        self.fail_after = None
        self.parent = books.get('parent', True)         # False: the provider has no parent event for temperature markets yet

    def markets(self):
        return [temperature_market(d) for d in self.days] + [culture_market(d) for d in self.days]

    def book(self, token, at, bid, ask):
        return {'event_type': 'book', 'token_id': token, 'ts': at, 'local_ts': at, 'seq': 1,
                'bids': json.dumps([[bid, 500]]), 'asks': json.dumps([[ask, 500]])}

    def answer(self, url, params):
        path = url.split('/v1/polymarket/')[1]
        self.calls.append(path)
        if self.fail_after is not None and len(self.calls) > self.fail_after:
            raise C.Stop('quota exhausted')
        if path == 'markets':
            query = params['query']
            rows = ([temperature_market(d) for d in self.days] if query.startswith('highest temperature')
                    else [culture_market(d) for d in self.days])
            return sorted(rows, key=lambda r: (-r['end_date'], r['condition_id']))     # the provider's order: newest end date first
        if path.startswith('markets/'):
            cid = path.split('/')[1]
            for d in self.days:
                if cid == temperature_market(d)['condition_id']:
                    return [{'condition_id': cid, 'description': self.describe(d)} | ({'event_id': 7_000_000 + d.toordinal()} if self.parent else {})]
            return [{'condition_id': cid, 'category': 'pop-culture', 'event_id': int(cid[-40:], 16) % 10 ** 12, 'description': 'film'}]
        if path == 'events':
            t = int(params['from_ms']) // 1000 + quotes.BEFORE_S
            rows = []
            for token in params['token_ids'].split(','):
                second = int(token) & 1
                if second and not self.second_book:
                    continue
                bid, ask = (self.ask_b - 0.01, self.ask_b) if second else (0.09, 0.10)
                rows += [self.book(token, t * 1000 - 5_000, bid, ask), self.book(token, t * 1000 + 610_000, bid, ask)]
            return {'events': rows, 'has_more': False}
        return []


@pytest.fixture
def lab(tmp_path, monkeypatch):
    """A replay working in tmp_path against a World and a fake chain."""
    box = {'world': None, 'chain': Chain(), 'tmp': tmp_path}

    class Transport:
        max_retries = 0
        bytes_downloaded, last_quota, last_notes = 100, {}, {}

        def get_json(self, url, params=None):
            return box['world'].answer(url, params or {})

    @contextlib.contextmanager
    def factory(label, reserve):
        yield Transport()
    box['factory'] = factory
    real = C.Vike
    monkeypatch.setattr(replay, 'Vike', lambda phase: real(phase, cfg=object(), state=tmp_path, transport_factory=factory))
    monkeypatch.setattr(C, 'RATE_PER_SECOND', 100_000.0)
    monkeypatch.setattr(replay, 'DIR', tmp_path / 'replay')
    monkeypatch.setattr(replay, 'STATE', tmp_path)
    monkeypatch.setattr(replay, 'CULTURE_QUERIES', ('box office',))
    monkeypatch.setattr(replay_eval, 'RESULTS', tmp_path / 'results')
    monkeypatch.setattr(preflight, 'OUT', tmp_path / 'preflight.json')
    monkeypatch.setattr(quotes, 'INDEX', tmp_path / 'windows.jsonl')
    monkeypatch.setattr(quotes, 'STATE', tmp_path)
    monkeypatch.setattr(dataset, 'STATE', tmp_path)
    monkeypatch.setattr(sample, 'guards', lambda: (H.ProtectedRegistry(), set(), set()))
    monkeypatch.setattr(rules, 'baseline', lambda: PINNED)
    monkeypatch.setattr(culture, 'training_identity', lambda: (set(), set()))
    monkeypatch.setattr(culture, 'metadata_cache', lambda: {})
    monkeypatch.setattr(replay, 'consumed_culture_events', lambda: set())
    days = [date(2027, 3, 1) - timedelta(days=i) for i in range(200)]
    monkeypatch.setattr(weather, 'station_data', lambda s, u, c=False: ({d: 10 for d in days}, {d: (10.0, 5) for d in days}))
    monkeypatch.setattr(weather, 'extend_ranges', lambda last: None)
    monkeypatch.setattr(rpc_module, 'RpcClient', lambda *a, **k: box['chain'])
    return box


def passed_preflight(**changes) -> dict:
    """A preflight record that passes for the cities pinned now, under the current binding."""
    cities = rules.baseline()
    n = {'true': len(preflight.DATES) * len(cities)}
    return {'schema': preflight.SCHEMA, 'binding': binding.check(), 'passed': True, 'stopped': None,
            'rules': {'by_city': {c: 'rules_confirmed' for c in cities}},
            'books': {'contracts': n['true'], 'incomplete_windows': 0, 'paired_decision': n, 'paired_execution': n}} | changes


def run(lab, now):
    preflight.OUT.write_text(json.dumps(passed_preflight()))
    return replay.run(now=now, progress=lambda *_: None)


def snapshot_then_replay(lab, t=T):
    """Run an hour before the instant and an hour after it. The snapshot's receipt is set before the instant (test clock)."""
    first = run(lab, t - 3_600)
    path = replay.snapshot_path(t)
    snap = json.loads(path.read_text())
    snap['received'] = t - 3_000
    path.write_text(json.dumps(snap))
    return first, run(lab, t + 3_600)


def books_of(lab):
    return replay.accounts(store.journals(replay.DIR))


# --- the daily cycle ----------------------------------------------------------------------------------------------------------
def test_one_instant_separate_accounts_own_second_book_and_never_twice(lab):
    lab['world'] = World([date(2026, 12, 9)])
    first, second = snapshot_then_replay(lab)
    assert first['instants'] == {} and first['next_snapshot']['rows'] == 2 and 'errors' not in first
    assert second['instants']['2026-12-08']['verdict'] == 'replay' and 'errors' not in second
    books = books_of(lab)
    for key, positions in books.items():
        assert all(p['category'] == ('weather' if key.startswith('weather|') else 'pop-culture') for p in positions)
    em1 = books['weather|EM1|reference']
    assert len(em1) == 1 and em1[0]['side'] == 'B' and em1[0]['price'] == 0.91 and em1[0]['token'].endswith(tokens_of(em1[0]['cid'])[1][-8:])
    assert books['weather|EM1-SPREAD1|reference']            # 1 cent spread passes the original gate
    assert books['culture|C1|reference'] and books['weather|W1|reference']
    assert 'culture|W1|reference' not in books and 'weather|C1|reference' not in books
    calls = len(lab['world'].calls)
    third = run(lab, T + 7_200)
    assert third['instants'] == {} and books_of(lab) == books
    assert not [c for c in lab['world'].calls[calls:] if c == 'events']


def test_the_second_outcome_is_priced_from_its_own_book_not_the_mirror(lab):
    """A mirrored first book would offer the second outcome at 0.91; its own book asks 0.97, above the ceiling."""
    lab['world'] = World([date(2026, 12, 9)], ask_b=0.97)
    snapshot_then_replay(lab)
    assert books_of(lab)['weather|EM1|reference'] == []


def test_an_unverified_second_book_rejects_the_acquisition(lab):
    lab['world'] = World([date(2026, 12, 9)], second_book=False)
    _, second = snapshot_then_replay(lab)
    assert books_of(lab)['weather|EM1|reference'] == []
    assert second['instants']['2026-12-08']['rejected_unverified_side']['weather|EM1'] == 1


def test_forecast_failure_leaves_the_other_models_working(lab, monkeypatch):
    lab['world'] = World([date(2026, 12, 9)])

    def broken(*a, **k):
        raise TimeoutError('forecast service down')
    monkeypatch.setattr(weather, 'station_data', broken)
    _, second = snapshot_then_replay(lab)
    books = books_of(lab)
    assert 'errors' not in second and books['weather|W1|reference'] == []
    assert books['weather|EM1|reference'] and books['weather|EM2-MF-0|reference'] is not None and books['culture|C1|reference']
    assert store.journals(replay.DIR)[0]['forecast_failures'] == {'TEST': 'TimeoutError'}
    assert not replay.weather_latch().exists()


def test_a_weather_data_refusal_is_latched_and_not_asked_again(lab, monkeypatch):
    lab['world'] = World([date(2026, 12, 9), date(2026, 12, 10)])
    calls = []

    def refused(*a, **k):
        calls.append(1)
        raise AccessRefused('HTTP 403')
    monkeypatch.setattr(weather, 'station_data', refused)
    snapshot_then_replay(lab)
    snapshot_then_replay(lab, T + DAY)
    assert replay.weather_latch().exists() and len(calls) == 1


def test_offline_runs_never_write_to_the_real_registry(tmp_path, monkeypatch):
    """Regression: with DIR and STATE both redirected, the test runs were appended to experiments/results/registry.jsonl."""
    real = replay.ROOT / 'experiments/results/registry.jsonl'
    before = real.read_bytes()
    monkeypatch.setattr(replay, 'STATE', tmp_path)
    monkeypatch.setattr(replay, 'DIR', tmp_path / 'replay')
    replay.registry({'stage': 'test'})
    assert real.read_bytes() == before and 'test' in (tmp_path / 'replay' / 'registry.jsonl').read_text()


# --- settlement and capital ---------------------------------------------------------------------------------------------------
def test_pending_until_the_chain_shows_a_result_then_settled_once(lab):
    lab['world'] = World([date(2026, 12, 9)])
    snapshot_then_replay(lab)
    held = books_of(lab)['weather|EM1|reference'][0]
    later = T + 3 * DAY                                      # the listed end is long past: that alone settles nothing
    out = run(lab, later)
    assert out['settlement']['verified'] == 0 and replay.proofs() == {}
    lab['chain'] = Chain({held['cid']: [0, 1_000_000]}, ts=later)
    out = run(lab, later + 60)
    assert out['settlement']['verified'] == 1
    account = replay.status()['accounts']['weather|EM1|reference']
    assert account['settled_verified'] == 1 and account['net_settled_usd'] == round(held['shares'] - held['cost'], 2)
    again = run(lab, later + 120)
    assert again['settlement']['verified'] == 0
    assert replay.status()['accounts']['weather|EM1|reference'] == account


def signal(cid, t, event='e', price=0.5, size=1000.0):
    return {'cid': cid, 'side': 'A', 'token': '1', 'status': 'fillable', 'price': price, 'size': size, 'rate': 0.0, 'event_id': event,
            't': t, 'category': 'weather'}


def test_capital_returns_only_after_the_resolution_was_final_before_the_instant():
    keys = {f'weather|EM1|{a}': [] for a in replay.ARMS}
    spent = [signal(f'c{i}', T, event=f'e{i}') | {'shares': 100.0, 'cost': 50.0, 'fee': 0.0} for i in range(10)]
    earlier = keys | {'weather|EM1|TARGET50': spent}                           # 500 of 1000 committed: the TARGET50 cap
    proof = {p['cid']: {'token_payouts': {'1': 1.0}, 'historical_available_at': T + DAY} for p in spent}
    new = {'weather|EM1': [signal('d', T + DAY, event='x')]}
    assert replay.allocate(new, earlier, proof, T + DAY)['weather|EM1|TARGET50'] == []        # final AT the instant: not yet
    later = replay.allocate(new, earlier, proof, T + DAY + 1)['weather|EM1|TARGET50']
    assert later and later[0]['cost'] == pytest.approx(0.05 * 1500)                            # realised 500 raised equity
    assert replay.allocate(new, earlier, {}, T + 40 * DAY)['weather|EM1|TARGET50'] == []       # unresolved: locked for ever


def test_a_released_position_is_never_bought_again():
    bought = signal('c', T) | {'shares': 20.0, 'cost': 10.0, 'fee': 0.0}
    earlier = {'weather|EM1|reference': [bought], 'weather|EM1|TARGET50': []}
    proof = {'c': {'token_payouts': {'1': 1.0}, 'historical_available_at': T + 1}}
    assert replay.allocate({'weather|EM1': [signal('c', T + DAY)]}, earlier, proof, T + DAY)['weather|EM1|reference'] == []


def test_a_weather_account_cannot_spend_culture_capital():
    earlier = {f'{s}|EM1|{a}': [] for s in ('weather', 'culture') for a in replay.ARMS}
    earlier['weather|EM1|TARGET50'] = [signal(f'c{i}', T, event=f'e{i}') | {'shares': 100.0, 'cost': 50.0} for i in range(10)]
    got = replay.allocate({'weather|EM1': [signal('w', T + DAY, event='w')], 'culture|EM1': [signal('k', T + DAY, event='k')]},
                          earlier, {}, T + DAY)
    assert got['weather|EM1|TARGET50'] == [] and got['culture|EM1|TARGET50'][0]['cost'] == pytest.approx(50.0)


# --- restarts, interruptions, quota -------------------------------------------------------------------------------------------
def test_missed_days_are_recorded_and_never_filled_in(lab):
    lab['world'] = World([date(2026, 12, 12)])
    out = run(lab, T + 3 * DAY + 3_600)
    assert [v['verdict'] for v in out['instants'].values()] == [
        'missed_older_than_24h', 'missed_older_than_24h', 'missed_older_than_24h', 'missed_no_universe_snapshot_before_the_instant']
    assert 'events' not in lab['world'].calls
    replay.snapshot_path(T).write_text(json.dumps({'instant': T, 'received': T - 100, 'rows': []}))          # a late arrival
    assert run(lab, T + 3 * DAY + 7_200)['instants'] == {}


def test_a_quota_stop_during_the_replay_journals_nothing_and_is_retried(lab):
    lab['world'] = World([date(2026, 12, 9), date(2026, 12, 10)])
    run(lab, T - 3_600)
    path = replay.snapshot_path(T)
    path.write_text(json.dumps(json.loads(path.read_text()) | {'received': T - 3_000}))
    lab['world'].fail_after = len(lab['world'].calls)
    out = run(lab, T + 3_600)
    assert 'instants' in out['stopped'] and store.journals(replay.DIR) == []
    assert 'settlement' in out and 'evaluation' in out and out['report']          # the other steps still ran
    lab['world'].fail_after = None
    assert run(lab, T + 7_200)['instants']['2026-12-08']['verdict'] == 'replay'


def test_a_quota_stop_during_the_snapshot_keeps_the_checked_cities(lab, monkeypatch):
    """Regression: the first live snapshot lost every city listed before the quota ran out."""
    order = lambda c: hashlib.sha256(f'2026-12-08:{c}'.encode()).hexdigest()
    later = next(f'city{i}' for i in range(100) if order(f'city{i}') > order('testville'))      # listed after testville
    monkeypatch.setattr(rules, 'baseline', lambda: PINNED | {later: PINNED['testville']})
    lab['world'] = World([date(2026, 12, 9)])
    lab['world'].fail_after = 2
    out = run(lab, T - 3_600)
    snap = json.loads(replay.snapshot_path(T).read_text())
    assert snap['incomplete'].endswith('quota exhausted') and [r['study'] for r in snap['rows']] == ['weather']
    assert out['next_snapshot']['rows'] == len(snap['rows'])


def test_frozen_files_are_write_once_and_tampering_stops_the_run(lab):
    lab['world'] = World([date(2026, 12, 9)])
    snapshot_then_replay(lab)
    with pytest.raises(FileExistsError):
        store.write_once(replay.snapshot_path(T), {})
    replay.snapshot_path(T).write_text(replay.snapshot_path(T).read_text() + ' ')
    with pytest.raises(store.Corrupted):
        run(lab, T + 7_200)


def test_a_changed_journal_breaks_the_chain(tmp_path):
    for t in (T, T + DAY):
        store.append_journal(tmp_path, {'instant': t, 'universe_sha256': None})
    first = tmp_path / 'instants' / f'{T}.json'
    first.write_text(first.read_text().replace(str(T), str(T - 1)))
    with pytest.raises(store.Corrupted):
        store.journals(tmp_path)
    with pytest.raises(store.Corrupted):
        store.append_journal(tmp_path, {'instant': T - DAY, 'universe_sha256': None})


def test_two_runs_cannot_overlap(tmp_path):
    with store.lock(tmp_path):
        with pytest.raises(store.Busy):
            with store.lock(tmp_path):
                pass


def test_torn_lines_from_an_interrupted_run_are_ignored(tmp_path, monkeypatch):
    monkeypatch.setattr(quotes, 'INDEX', tmp_path / 'w.jsonl')
    quotes.INDEX.write_text('{"t": 1, "tokens": ["1"], "complete": true}\n{"t": 2, "tok')
    assert [w['t'] for w in quotes.done()] == [1]
    log = tmp_path / 'requests.jsonl'
    log.write_text('{"phase": "replay", "utc": "x", "bytes": 1}\n{"pha')
    assert len(C.Vike('replay', cfg=object(), state=tmp_path).entries()) == 1


# --- the turn of the year -----------------------------------------------------------------------------------------------------
def test_the_year_is_read_from_the_slug():
    m = sample.WEATHER_SLUG.match('highest-temperature-in-nyc-on-january-1-2027-40-41f')
    assert sample.slug_date(m) == date(2027, 1, 1) and m['city'] == 'nyc' and m['bracket'] == '40-41f'
    assert sample.slug_date(sample.WEATHER_SLUG.match('highest-temperature-in-nyc-on-february-30-2027-40-41f')) is None
    assert sample.WEATHER_SLUG.match('highest-temperature-in-nyc-on-january-1-40-41f') is None


def test_the_sixty_instants_cross_the_year_and_stop():
    days = [replay.day_of(t) for t in replay.instants_between(replay.first_instant(), replay.first_instant() + 90 * DAY)]
    assert len(days) == 60 and days[0] == date(2026, 12, 8) and days[-1] == date(2027, 2, 5)
    assert date(2026, 12, 31) in days and date(2027, 1, 1) in days


def test_a_new_year_market_is_snapshotted_replayed_and_not_confused_with_last_year(lab):
    t = sample.decision_ts(date(2026, 12, 31))
    lab['world'] = World([date(2027, 1, 1), date(2026, 1, 1)])
    replay.DIR.mkdir(parents=True)
    run(lab, t - 3_600)
    snap = json.loads(replay.snapshot_path(t).read_text())
    assert [r['obs_date'] for r in snap['rows'] if r['study'] == 'weather'] == ['2027-01-01']
    replay.snapshot_path(t).write_text(json.dumps(snap | {'received': t - 3_000}))
    out = run(lab, t + 3_600)
    assert out['instants']['2026-12-31']['verdict'] == 'replay' and 'errors' not in out
    assert books_of(lab)['weather|EM1|reference'][0]['obs_date'] == '2027-01-01'


def test_no_snapshot_after_the_registered_campaign(lab):
    lab['world'] = World([date(2027, 2, 7)])
    assert replay.take_snapshot(None, replay.last_instant() + 3_600)['status'] == 'the registered campaign is over'


def test_a_snapshot_taken_before_the_markets_are_listed_is_not_frozen(lab):
    lab['world'] = World([])
    out = run(lab, T - 3_600)
    assert out['next_snapshot']['status'].startswith('NOT written') and not replay.snapshot_path(T).exists()
    lab['world'] = World([date(2026, 12, 9)])
    assert run(lab, T - 3_000)['next_snapshot']['rows'] == 2


def test_listed_but_inadmissible_temperature_markets_do_not_block_the_culture_snapshot(lab, monkeypatch):
    lab['world'] = World([date(2026, 12, 9)])
    monkeypatch.setattr(replay, 'structure', lambda cid, tokens: None if cid == temperature_market(date(2026, 12, 9))['condition_id'] else 'v2_negrisk')
    monkeypatch.setattr(sample, 'refusal', lambda *a, **k: 'token_mapping_unverifiable')
    run(lab, T - 3_600)
    snap = json.loads(replay.snapshot_path(T).read_text())
    assert snap['weather_series'] == {'testville': 'no_admissible_market'} and [r['study'] for r in snap['rows']] == ['culture']


# --- rules ----------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('change', [
    {'station': 'OTHR', 'name': 'Other Airport'}, {'unit': 'Fahrenheit'}, {'extra': ' A value ending in half is rounded down.'},
])
def test_a_changed_rule_leaves_the_series_out(lab, change):
    lab['world'] = World([date(2026, 12, 9)], describe=lambda d: description(d, **change))
    run(lab, T - 3_600)
    snap = json.loads(replay.snapshot_path(T).read_text())
    assert [r['study'] for r in snap['rows']] == ['culture']
    assert snap['weather_series']['testville'].startswith('refused') and snap['excluded']['rules_not_confirmed'] == 1


def test_rules_check_names_the_date_and_the_source():
    day = date(2027, 1, 1)
    assert rules.check('testville', {'description': description(day)}, day, PINNED)['station'] == 'TEST'
    for meta, target in (({'description': description(day)}, day + timedelta(days=1)),
                         ({'description': description(day).replace('aviationweather.gov', 'example.org')}, day),
                         ({'description': description(day), 'resolution_source': 'https://www.wunderground.com'}, day),
                         ({'description': None}, day)):
        with pytest.raises(rules.RulesChanged):
            rules.check('testville', meta, target, PINNED)
    with pytest.raises(rules.RulesChanged):
        rules.check('unknown-city', {'description': description(day)}, day, PINNED)


def test_the_committed_baseline_has_the_twenty_series_and_one_text_per_unit():
    data = json.loads(rules.BASELINE.read_text())
    assert len(data['cities']) == 20 and set(data['templates']) == {'c', 'f'}
    assert {c['station'] for c in data['cities'].values()} <= set(weather.ZONES)


def test_events_scored_in_vike_exp_1_are_not_new(lab, monkeypatch):
    lab['world'] = World([date(2026, 12, 9)])
    cid = culture_market(date(2026, 12, 9))['condition_id']
    monkeypatch.setattr(replay, 'consumed_culture_events', lambda: {f'ev:{int(cid[-40:], 16) % 10 ** 12}'})
    run(lab, T - 3_600)
    snap = json.loads(replay.snapshot_path(T).read_text())
    assert snap['excluded']['event_scored_in_VIKE_EXP_1'] == 1 and [r['study'] for r in snap['rows']] == ['weather']


def test_the_original_spread_gate_is_two_cents_on_the_chosen_side():
    base = {'p:EM1': 0.01, 'se:EM1': 0.0, 'p': 0.10, 'bid': 0.09, 'ask': 0.11, 'x_ts': 1.0, 'x_bid': 0.09, 'x_ask': 0.11,
            'x_bid_size': 100.0, 'x_ask_size': 100.0, 'category': 'weather', 'cid': 'c', 'event_id': 'e', 't': T,
            'x_b_ask': 0.91, 'x_b_ask_size': 100.0}
    tight = economics.signals(pl.DataFrame([base | {'b_ask': 0.91, 'b_bid': 0.89}]), 'EM1', actual_books=True)[0]
    wide = economics.signals(pl.DataFrame([base | {'b_ask': 0.91, 'b_bid': 0.85}]), 'EM1', actual_books=True)[0]
    assert tight['decision_spread'] <= replay.SPREAD1_MAX + 1e-9 < wide['decision_spread'] and wide['status'] == 'fillable'


# --- the registered evaluation points -------------------------------------------------------------------------------------------
def journal_world(tmp_path, monkeypatch, days, positions_per_day=3, culture_per_day=0):
    monkeypatch.setattr(replay, 'DIR', tmp_path / 'replay')
    monkeypatch.setattr(replay, 'STATE', tmp_path)
    monkeypatch.setattr(replay_eval, 'RESULTS', tmp_path / 'results')
    proof = {}
    for n in range(days):
        t = T + n * DAY
        rows, positions = [], []
        for i in range(positions_per_day):
            cid = f'w{n}-{i}'
            won = i != 0 or n % 3 == 0
            rows.append({'cid': cid, 'study': 'weather', 'event_id': f'wx:{n}', 't': t, 'p': 0.10, 'end_ts': t + 3600, 'scored': True,
                         'token_a': 'A', 'token_b': 'B', 'p:EM1': 0.06, 'p:EM2-MF-0': 0.09, 'p:W1': 0.2})
            positions.append(signal(cid, t, event=f'wx:{n}', price=0.9) | {'side': 'B', 'token': 'B', 'shares': 10.0, 'cost': 9.0, 'fee': 0.0,
                                                                          'city': 'nyc', 'obs_date': str(n)})
            proof[cid] = {'condition_id': cid, 'status': 'verified', 'token_payouts': {'A': 0.0 if won else 1.0, 'B': 1.0 if won else 0.0},
                          'historical_available_at': t + DAY}
        for i in range(culture_per_day):
            cid = f'k{n}-{i}'
            rows.append({'cid': cid, 'study': 'culture', 'event_id': f'ev:{n}-{i}', 't': t, 'p': 0.10, 'end_ts': t + 3600, 'scored': True,
                         'token_a': 'A', 'token_b': 'B', 'p:C1': 0.05})
            proof[cid] = {'condition_id': cid, 'status': 'verified', 'token_payouts': {'A': 1.0 if (n + i) % 11 == 0 else 0.0, 'B': 0.0},
                          'historical_available_at': t + DAY}
        store.append_journal(replay.DIR, {'instant': t, 'date': str(n), 'verdict': 'replay', 'universe_sha256': None, 'rows': rows,
                                          'positions': {replay_eval.PRIMARY: positions}})
    (replay.DIR / 'proofs.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in proof.values()))
    return proof


def test_nothing_is_computed_before_the_counts_are_met(tmp_path, monkeypatch):
    journal_world(tmp_path, monkeypatch, days=29, positions_per_day=8, culture_per_day=3)
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: pytest.fail('no outcome may be asked for yet'))
    out = replay_eval.run_due(None, T + 40 * DAY)                      # 232 positions but 29 dates; 87 culture events
    assert out == {'R_W': 'evaluation point not reached', 'R_C': 'evaluation point not reached'}
    assert not replay_eval.RESULTS.exists()


def test_each_hypothesis_is_computed_once_at_the_first_instant_that_meets_it(tmp_path, monkeypatch):
    journal_world(tmp_path, monkeypatch, days=40, positions_per_day=8, culture_per_day=3)
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: {'complete': True})
    out = replay_eval.run_due(None, T + 60 * DAY)
    assert out == {'R_W': 'evaluated', 'R_C': 'evaluated'}
    r_w = json.loads((replay_eval.RESULTS / 'R_W.json').read_text())
    r_c = json.loads((replay_eval.RESULTS / 'R_C.json').read_text())
    assert r_w['T'] == T + 29 * DAY and r_w['positions'] == 240 and r_w['primary']['decision_dates'] == 30
    assert r_c['T'] == T + 33 * DAY and r_c['events'] == 102
    assert set(r_w['same_rows_EM1_EM2_market']) == {'EM1_vs_market', 'EM2-MF-0_vs_market', 'EM1_vs_EM2-MF-0'}
    assert r_w['band_5_to_15_cents']['rows'] == 240 and 'observed_frequency_95_by_dates' in r_w['band_5_to_15_cents']
    assert replay_eval.run_due(None, T + 61 * DAY) == {'R_W': 'already evaluated', 'R_C': 'already evaluated'}


def test_waiting_for_settlements_then_grace_with_the_unsettled_reported(tmp_path, monkeypatch):
    proof = journal_world(tmp_path, monkeypatch, days=31, positions_per_day=8)
    del proof['w0-1']
    (replay.DIR / 'proofs.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in proof.values()))
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: {'complete': True})
    t_29 = T + 29 * DAY
    assert replay_eval.run_due(None, t_29 + 2 * DAY)['R_W'] == 'waiting for settlements'
    assert replay_eval.run_due(None, t_29 + replay_eval.GRACE + 1)['R_W'] == 'evaluated'
    r_w = json.loads((replay_eval.RESULTS / 'R_W.json').read_text())
    assert r_w['unsettled'] == 1 and r_w['settled'] == 239 and r_w['primary_if_unsettled_all_lost']['return_per_dollar'] < r_w['primary']['return_per_dollar']


def test_fractional_culture_payouts_do_not_count_toward_the_hundred_events(tmp_path, monkeypatch):
    proof = journal_world(tmp_path, monkeypatch, days=34, positions_per_day=0, culture_per_day=3)       # 102 events at day 34
    for cid in ('k0-0', 'k0-1', 'k0-2'):
        proof[cid]['token_payouts'] = {'A': 0.5, 'B': 0.5}
    assert replay_eval.ready_r_c(store.journals(replay.DIR), proof, T + 90 * DAY) is None


def test_shortfall_is_reported_after_sixty_instants_instead_of_a_test(tmp_path, monkeypatch):
    journal_world(tmp_path, monkeypatch, days=60, positions_per_day=1)
    out = replay_eval.run_due(None, replay.last_instant() + DAY)
    assert out == {'R_W': 'shortfall reported', 'R_C': 'shortfall reported'}
    assert replay_eval.verdicts()['R_W'] == {'status': 'SHORTFALL, not tested', 'positions': 60, 'decision_dates': 60}


def test_a_lone_result_needs_half_the_alpha(tmp_path, monkeypatch):
    monkeypatch.setattr(replay_eval, 'RESULTS', tmp_path)
    stored = {'hypothesis': 'R_W', 'primary': {'p': 0.03, 'return_per_dollar': 0.1, 'date_block_95': [0.01, 0.2]}}
    (tmp_path / 'R_W.json').write_text(json.dumps(stored))
    assert replay_eval.verdicts()['R_W'] == {'status': 'NOT_DEMONSTRATED', 'holm_p': 0.06, 'conditional_on_assumed_fees': True}
    other = {'hypothesis': 'R_C', 'C1_vs_market': {'log_loss': {'p': 0.01, 'difference': -0.01, 'date_blocks': {'hi': -0.001},
                                                               'halves': [-0.01, -0.01]}}}
    (tmp_path / 'R_C.json').write_text(json.dumps(other))
    assert {k: v['status'] for k, v in replay_eval.verdicts().items()} == {'R_W': 'DEMONSTRATED', 'R_C': 'DEMONSTRATED'}


def test_status_reports_concentration_without_a_test(tmp_path, monkeypatch):
    journal_world(tmp_path, monkeypatch, days=3)
    s = replay_status.summary(T + 10 * DAY)
    c = s['concentration'][replay_eval.PRIMARY]
    assert c['by_date']['groups'] == 3 and c['by_region'] == {'groups': 1, 'largest': 'North America', 'largest_share': 1.0}
    text = replay_status.render(s, {})
    assert 'Weather concentration' in text and 'p-value' not in text
    rows = [line for line in text.splitlines() if line.startswith('| weather, EM1, reference')]
    assert [line.count('|') for line in rows] == [8, 8, 7]        # regression: bars in account names broke the tables (accounts, regimes, concentration)


# --- preflight --------------------------------------------------------------------------------------------------------------------
def test_preflight_compares_both_books_without_any_outcome(lab, monkeypatch, tmp_path):
    lab['world'] = World([date(2026, 12, 4), date(2026, 12, 6)])
    monkeypatch.setattr(preflight, 'OUT', tmp_path / 'preflight.json')
    monkeypatch.setattr(preflight, 'cached_listings', lambda: {m['condition_id']: m for m in lab['world'].markets()})
    out = preflight.run(replay.Vike('replay'))
    assert out['books']['contracts'] == 2 and out['books']['quotes_mirror'] == {'true': 2, 'checked': 2}
    assert out['rules']['confirmed'] == 1 and out['passed']
    assert not [c for c in lab['world'].calls if 'settlements' in c]
    other = World([date(2026, 12, 4), date(2026, 12, 6)], describe=lambda d: description(d, unit='Fahrenheit'))
    lab['world'] = other
    monkeypatch.setattr(rules, 'baseline', lambda: PINNED | {'testville2': PINNED['testville']})
    refused = preflight.run(C.Vike('preflight', cfg=object(), state=tmp_path / 'again', transport_factory=lab['factory']))
    assert refused['rules']['by_city']['testville'].startswith('refused') and not refused['passed']
    assert preflight.compare(
        [lab['world'].book('1', T * 1000 - 1, 0.09, 0.10)], [lab['world'].book('2', T * 1000 - 1, 0.94, 0.95)], T)['quotes_mirror'] is False
