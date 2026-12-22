"""Final acceptance of the daily replay (amendments REPLAY-1-A9 to A16): one regression test or more per defect. No network."""
from __future__ import annotations

import hashlib
import json
from datetime import date

import pytest

import appl.ingestion.rpc as rpc_module
from appl.multi_strategy import holdout_identity as H
from appl.vike_research import binding, chain, cli, preflight, quotes, replay, replay_eval, replay_status, rules, sample, store
from appl.vike_research import client as C
from test_settlement_v2 import Chain, cid_of, tokens_of
from test_vike_replay import (DAY, T, World, books_of, culture_market, journal_world, lab, passed_preflight, run, snapshot_then_replay,
                              temperature_market)

DAY9 = date(2026, 12, 9)
quiet = lambda *_: None


def snapshot(t=T):
    return json.loads(replay.snapshot_path(t).read_text())


# --- 1. the gate inside the entry point ---------------------------------------------------------------------------------------
@pytest.mark.parametrize('record', [
    None,                                                                   # never run
    'not json',
    {'passed': True},                                                       # the older form
    {'passed': False},
    {'binding': 'made under another configuration'},
    {'schema': 1},
    {'stopped': 'quota'},
    {'books': {'contracts': 2, 'incomplete_windows': 1, 'paired_decision': {'true': 2}, 'paired_execution': {'true': 2}}},
])
def test_without_a_passed_compatible_preflight_nothing_is_requested(lab, record):
    lab['world'] = World([DAY9])
    if record is not None:
        text = record if isinstance(record, str) else json.dumps(record if record == {'passed': True} else passed_preflight(**record))
        preflight.OUT.write_text(text)
    with pytest.raises(preflight.Blocked):
        replay.run(now=T - 3_600, progress=quiet)
    assert lab['world'].calls == [] and lab['chain'].reads == [] and not replay.snapshot_path(T).exists()


def test_the_command_says_blocked_and_returns_an_error(lab, capsys):
    lab['world'] = World([DAY9])
    assert cli.main(['replay']) == 3                      # amendment A18: a blocked run has its own exit code
    assert 'REPLAY BLOCKED, nothing was requested' in capsys.readouterr().out and lab['world'].calls == []


# --- 2. what passing means ----------------------------------------------------------------------------------------------------
def twenty_city_record(confirmed=20, contracts=40, incomplete=0, decision=10, execution=10, mirrors=0):
    cities = sorted(rules.baseline())
    return {'stopped': None, 'rules': {'by_city': {c: 'rules_confirmed' for c in cities[:confirmed]}},
            'books': {'contracts': contracts, 'incomplete_windows': incomplete, 'paired_decision': {'true': decision},
                      'paired_execution': {'true': execution}, 'quotes_mirror': {'true': mirrors, 'checked': contracts}}}


def test_all_twenty_cities_all_checks_and_paired_books_are_required_but_not_mirrors():
    pinned = rules.baseline()
    assert len(pinned) == 20 and preflight.failures(twenty_city_record(), pinned) == []
    for weak in ({'confirmed': 19}, {'contracts': 39}, {'incomplete': 1}, {'decision': 9}, {'execution': 9}):
        assert preflight.failures(twenty_city_record(**weak), pinned), weak


def preflight_world(lab, monkeypatch, **books):
    lab['world'] = World(list(preflight.DATES), **books)
    monkeypatch.setattr(preflight, 'cached_listings', lambda: {m['condition_id']: m for m in lab['world'].markets()})
    return preflight.run(replay.Vike('preflight'), progress=quiet)


def test_preflight_passes_on_books_that_are_not_mirrors_and_reports_coverage(lab, monkeypatch):
    out = preflight_world(lab, monkeypatch, ask_b=0.97)
    assert out['passed'] and out['failures'] == [] and out['books']['quotes_mirror']['true'] == 0
    assert out['books']['paired_decision'] == {'true': 2, 'checked': 2} and out['books']['paired_execution']['true'] == 2
    assert out['books']['by_date']['2026-12-06'] == {'contracts': 1, 'paired_decision': 1, 'paired_execution': 1}
    assert preflight.require(binding.check())['passed']


def test_preflight_fails_without_observations_of_the_second_book(lab, monkeypatch):
    out = preflight_world(lab, monkeypatch, second_book=False)
    assert not out['passed'] and out['books']['paired_decision']['true'] == 0
    with pytest.raises(preflight.Blocked, match='both books'):
        preflight.require(binding.check())


# --- 3. the protected parent event -----------------------------------------------------------------------------------------------
def protect(monkeypatch, **identities):
    monkeypatch.setattr(sample, 'guards', lambda: (H.ProtectedRegistry(**identities), set(), set()))


def event_of(cid):
    return int(cid[-40:], 16) % 10 ** 12


def test_a_new_condition_of_a_protected_culture_event_is_not_admitted(lab, monkeypatch):
    lab['world'] = World([DAY9])
    protect(monkeypatch, events={str(event_of(culture_market(DAY9)['condition_id']))})
    run(lab, T - 3_600)
    snap = snapshot()
    assert [r['study'] for r in snap['rows']] == ['weather'] and snap['excluded']['protected:identity:event'] == 1


class WeatherEvent(World):
    def answer(self, url, params):
        got = super().answer(url, params)
        if url.endswith(temperature_market(DAY9)['condition_id']):
            got[0]['event_id'] = 4242
        return got


def test_a_temperature_market_of_a_protected_event_is_not_admitted(lab, monkeypatch):
    lab['world'] = WeatherEvent([DAY9])
    protect(monkeypatch, events={'4242'})
    run(lab, T - 3_600)
    snap = snapshot()
    assert [r['study'] for r in snap['rows']] == ['culture'] and snap['weather_series']['testville'] == 'protected_event'


@pytest.mark.parametrize('change, reason', [
    ({'conditions': lambda m: {m['condition_id'].lower()}}, 'protected:identity:condition'),
    ({'tokens': lambda m: {m['token_ids'][1]}}, 'protected:identity:token'),
    ({'families': lambda m: {H.slug_family(m['slug'])}}, 'protected:related:slug_family'),
    ({'stems': lambda m: {H.series_stem(m['slug'])}}, 'protected:related:recurring_series'),
    ({'seen_c': lambda m: {m['condition_id'].lower()}}, 'consumed_by_experiment_1_or_2'),
    ({'seen_t': lambda m: {m['token_ids'][0]}}, 'consumed_by_experiment_1_or_2'),
    ({'row': lambda m: {'slug': 'polyv2-' + m['slug']}}, 'polyv2_unverifiable'),
    ({'row': lambda m: {'end_date': sample.decision_ts(date(2026, 11, 16)) * 1000}}, 'protected:date:scheduled_end_in_window_or_margin'),
])
def test_the_other_registered_identity_exclusions_apply_to_new_system_markets(change, reason):
    market = culture_market(DAY9)
    parts = {k: f(market) for k, f in change.items()}
    row = market | parts.pop('row', {})
    seen_c, seen_t = parts.pop('seen_c', set()), parts.pop('seen_t', set())
    assert replay.admissible(row, H.ProtectedRegistry(**parts), seen_c, seen_t) == reason
    assert replay.admissible(market, H.ProtectedRegistry(), set(), set()) is None


# --- 4. at most four markets per event --------------------------------------------------------------------------------------------
def film(i, end_day=DAY9):
    cid = cid_of(2, base=7_000_000 + i, arity=9, index=0)
    return {'condition_id': cid, 'slug': f'film-{i}-gross-more', 'token_ids': tokens_of(cid),
            'end_date': sample.decision_ts(end_day) * 1000 + 3_600_000}


class OneEvent(World):
    """Every culture market belongs to event 555, each under its own slug family."""

    def __init__(self, films, reverse=False):
        super().__init__([DAY9])
        self.films, self.reverse = films, reverse

    def answer(self, url, params):
        path = url.split('/v1/polymarket/')[1]
        if path == 'markets' and not params['query'].startswith('highest'):
            return list(reversed(self.films)) if self.reverse else self.films
        if path.startswith('markets/') and path.split('/')[1] in {f['condition_id'] for f in self.films}:
            return [{'condition_id': path.split('/')[1], 'category': 'pop-culture', 'event_id': 555}]
        return super().answer(url, params)


def first_four(films):
    order = lambda f: hashlib.sha256(f"culture:{f['condition_id']}".encode()).hexdigest()
    return {f['condition_id'] for f in sorted(films, key=order)[:4]}


@pytest.mark.parametrize('reverse', [False, True])
def test_four_markets_of_an_event_chosen_by_hash(lab, reverse):
    films = [film(i) for i in range(7)]
    lab['world'] = OneEvent(films, reverse)
    run(lab, T - 3_600)
    snap = snapshot()
    assert {r['cid'] for r in snap['rows'] if r['study'] == 'culture'} == first_four(films)
    assert snap['excluded']['over_markets_per_event_cap'] == 3


def test_the_limit_per_event_holds_over_the_campaign(lab):
    lab['world'] = OneEvent([film(i) for i in range(4)])
    run(lab, T - 3_600)
    lab['world'] = OneEvent([film(i, date(2026, 12, 10)) for i in range(10, 13)])
    lab['world'].days = [date(2026, 12, 10)]
    replay.take_snapshot(replay.Vike('replay'), T + DAY - 3_600, quiet)
    assert [r for r in snapshot(T + DAY)['rows'] if r['study'] == 'culture'] == []
    assert snapshot(T + DAY)['excluded']['over_markets_per_event_cap'] == 3


# --- 5. paginated quote windows -------------------------------------------------------------------------------------------------
class Paged(World):
    """The window of the chosen tokens comes in `pages` pages (None: it never ends)."""

    def __init__(self, tokens, pages):
        super().__init__([DAY9])
        self.paged, self.pages, self.asked = set(tokens), pages, []

    def answer(self, url, params):
        got = super().answer(url, params)
        if url.endswith('/events') and params['token_ids'] in self.paged:
            n = int(params.get('cursor', 0))
            self.asked.append(n)
            last = self.pages is not None and n == self.pages - 1
            return {'events': got['events'] if n == 0 else [], 'has_more': not last, 'next_cursor': None if last else str(n + 1)}
        return got


def test_a_window_that_cannot_be_completed_is_journaled_as_partial(lab, monkeypatch):
    monkeypatch.setattr(quotes, 'CHUNK', 1)
    monkeypatch.setattr(quotes, 'MAX_PAGES', 3)
    market = temperature_market(DAY9)
    lab['world'] = Paged([market['token_ids'][1]], None)
    _, second = snapshot_then_replay(lab)
    record = store.journals(replay.DIR)[0]
    assert lab['world'].asked == [0, 1, 2]                                              # bounded
    assert record['partial'] and record['missing_observations'] == {'first_book': [], 'second_book': [market['condition_id']]}
    assert second['instants']['2026-12-08']['coverage']['without_complete_window_second'] == 1
    assert books_of(lab)['weather|EM1|reference'] == []                                 # the unobserved side is not bought
    status = replay_status.render(replay.status(), {})
    assert "Partial days: ['2026-12-08']" in status


def test_a_paginated_window_resumes_after_a_stop_without_asking_the_same_page_twice(lab, monkeypatch):
    monkeypatch.setattr(quotes, 'CHUNK', 1)
    token = temperature_market(DAY9)['token_ids'][0]
    lab['world'] = Paged([token], 3)
    first = run(lab, T - 3_600)
    assert first['next_snapshot']['rows'] == 2
    path = replay.snapshot_path(T)
    path.write_text(json.dumps(snapshot() | {'received': T - 3_000}))
    world = lab['world']

    original = world.answer

    def stop_at_the_second_page(url, params):
        if url.endswith('/events') and params.get('cursor') == '1' and 'resumed' not in world.__dict__:
            raise C.Stop('quota exhausted')
        return original(url, params)
    world.answer = stop_at_the_second_page
    out = run(lab, T + 3_600)
    assert 'instants' in out['stopped'] and store.journals(replay.DIR) == []
    world.resumed = True
    run(lab, T + 7_200)
    record = store.journals(replay.DIR)[0]
    assert record['partial'] is False and world.asked == [0, 1, 2]


def test_a_missed_instant_records_how_many_markets_were_never_observed(lab):
    lab['world'] = World([DAY9])
    run(lab, T - 3_600)
    run(lab, T + 3 * DAY)
    first = store.journals(replay.DIR)[0]
    assert first['verdict'] == 'missed_older_than_24h' and first['counts'] == {'universe': 2, 'rows': 0}
    assert replay_eval.coverage(store.journals(replay.DIR))['markets_listed_in_missed_instants'] == 2


def test_a_fresh_request_never_replaces_a_recorded_response(lab):
    """Regression: the daily temperature listing has the cache key of VIKE-EXP-1's discovery listing and overwrote it."""
    lab['world'] = World([date(2026, 12, 4)])
    vike = replay.Vike('replay')
    params = {'query': 'highest temperature testville', 'limit': 100}
    old = vike.get('discovery', '/v1/polymarket/markets', params)
    lab['world'] = World([DAY9])
    assert vike.get('snapshot', '/v1/polymarket/markets', params, fresh=True) != old
    assert vike.get('reread', '/v1/polymarket/markets', params) == old


# --- 6. every hypothesis ends -----------------------------------------------------------------------------------------------------
def short_of_settlements(tmp_path, monkeypatch, verified):
    """31 days with 8 positions each (the opening counts are met) of which only `verified` are settled."""
    proof = journal_world(tmp_path, monkeypatch, days=31, positions_per_day=8)
    kept = dict(list(proof.items())[:verified])
    (replay.DIR / 'proofs.jsonl').write_text(''.join(json.dumps(r) + '\n' for r in kept.values()))


def test_a_settlement_shortfall_ends_at_the_deadline(tmp_path, monkeypatch):
    short_of_settlements(tmp_path, monkeypatch, verified=150)
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: {'complete': True})
    deadline = replay_eval.settlement_deadline()
    assert str(replay.day_of(deadline)) == '2027-03-07'
    assert replay_eval.run_due(None, deadline - 1)['R_W'] == 'waiting for settlements'
    assert replay_eval.run_due(None, deadline)['R_W'] == 'shortfall reported'
    got = replay_eval.verdicts()['R_W']
    assert got['status'] == 'SHORTFALL, not tested' and got['positions_opened'] == 248 and got['positions_verified'] == 150
    assert got['decision_dates_opened'] == 31 and got['positions_needed'] == 200
    assert replay_eval.run_due(None, deadline + DAY)['R_W'] == 'already evaluated'


def test_an_incomplete_settlement_pass_only_delays_until_the_hard_deadline(tmp_path, monkeypatch):
    short_of_settlements(tmp_path, monkeypatch, verified=150)
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: {'complete': False, 'stopped': 'refused'})
    assert replay_eval.run_due(None, replay_eval.settlement_deadline() + DAY)['R_W'] == 'waiting for settlements'
    assert replay_eval.run_due(None, replay_eval.settlement_deadline(hard=True))['R_W'] == 'shortfall reported'
    got = replay_eval.verdicts()['R_W']
    assert got['last_settlement_pass_complete'] is False and got['last_settlement_pass_stopped'] == 'refused'


def test_enough_settlements_are_still_tested_after_the_deadline(tmp_path, monkeypatch):
    short_of_settlements(tmp_path, monkeypatch, verified=240)
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: {'complete': False, 'stopped': 'down'})
    assert replay_eval.run_due(None, replay_eval.settlement_deadline(hard=True))['R_W'] == 'evaluated'


# --- 7. the binding ----------------------------------------------------------------------------------------------------------------
def test_the_committed_binding_matches_the_frozen_files():
    manifest = json.loads(binding.MANIFEST.read_text())
    assert binding.check() == binding.fingerprint()
    for name in ('config/weather_series_rules.json', 'experiments/manifests/em2_frozen.json',
                 'experiments/manifests/frozen_v3_candidates.json', 'experiments/manifests/vike_culture_frozen.json',
                 'reports/vike_replay_readiness/registration_amendments.yaml', 'reports/vike_expanded_research/replay_registration.yaml'):
        assert name in manifest['files']


@pytest.mark.parametrize('damage', [
    lambda m: m['files'].update({'config/weather_series_rules.json': '0' * 64}),
    lambda m: m['files'].update({'experiments/manifests/em2_frozen.json': '0' * 64}),
    lambda m: m['files'].update({'reports/vike_replay_readiness/registration_amendments.yaml': '0' * 64}),
    lambda m: m['policy'].update({'spread1_max': 0.5}),
])
def test_an_incompatible_change_stops_the_run_before_any_request(lab, monkeypatch, damage):
    lab['world'] = World([DAY9])
    preflight.OUT.write_text(json.dumps(passed_preflight()))
    manifest = json.loads(binding.MANIFEST.read_text())
    damage(manifest)
    other = lab['tmp'] / 'binding.json'
    other.write_text(json.dumps(manifest))
    monkeypatch.setattr(binding, 'MANIFEST', other)
    with pytest.raises(binding.Incompatible):
        replay.run(now=T - 3_600, progress=quiet)
    with pytest.raises(binding.Incompatible):
        preflight.run(replay.Vike('preflight'), progress=quiet)
    assert lab['world'].calls == []


def test_a_changed_portfolio_constant_is_incompatible(monkeypatch):
    monkeypatch.setattr(replay, 'ARMS', ('reference',))
    with pytest.raises(binding.Incompatible, match='policy:arms'):
        binding.check()


def test_journals_of_an_undeclared_binding_are_refused():
    binding.check_journals([{'date': 'a', 'binding': binding.fingerprint()}])
    with pytest.raises(binding.Incompatible):
        binding.check_journals([{'date': 'a', 'binding': 'f' * 64}])


# --- 8 and 10. what the final result says ------------------------------------------------------------------------------------------
def test_the_result_is_conditional_on_fees_and_shows_three_and_seven_day_blocks(tmp_path, monkeypatch):
    journal_world(tmp_path, monkeypatch, days=40, positions_per_day=8)
    monkeypatch.setattr(replay, 'verify_conditions', lambda *a, **k: {'complete': True})
    replay_eval.run_due(None, T + 60 * DAY)
    result = json.loads((replay_eval.RESULTS / 'R_W.json').read_text())
    blocks = {b['block_days']: b for b in result['consecutive_date_blocks_descriptive']}
    assert blocks[3]['blocks'] == 10 and blocks[7]['blocks'] == 5 and 'p' not in blocks[3]
    assert blocks[3]['return_per_dollar'] == pytest.approx(result['primary']['return_per_dollar'])
    assert result['primary']['decision_dates'] == 30                       # the registered test is unchanged
    assert result['fee_basis']['conditional_on_assumed_fees'] and not result['fee_basis']['verified_per_market']
    assert {'no_fees', 'double_fees', 'one_tick_worse', 'two_ticks_worse'} <= set(result['reference_account'])


# --- 9. chain reads ---------------------------------------------------------------------------------------------------------------
class Refusing(Chain):
    asked = 0

    def call(self, method, params=None):
        type(self).asked += 1
        raise rpc_module.RpcRefused('HTTP 429')


def test_a_refused_endpoint_is_not_asked_again_by_this_run_or_the_next(lab):
    lab['world'] = World([DAY9])
    snapshot_then_replay(lab)
    Refusing.asked = 0
    lab['chain'] = Refusing()
    out = run(lab, T + DAY)
    assert 'refused' in out['settlement']['stopped'] and Refusing.asked == 1 and (replay.DIR / 'rpc_refused.json').exists()
    run(lab, T + 2 * DAY)
    assert Refusing.asked == 1
    assert 'Polygon endpoint refused' in replay_status.render(replay.status(), {})


def test_chain_reads_are_capped_per_run_and_counted_across_runs(tmp_path, monkeypatch):
    monkeypatch.setattr(rpc_module, 'RpcClient', lambda *a, **k: Chain())
    monkeypatch.setattr(chain, 'LIMITS', {'run': (3, 10 ** 9), 'day': (5, 10 ** 9), 'campaign': (100, 10 ** 9)})
    first = chain.Session(tmp_path)
    for _ in range(3):
        first.call('eth_blockNumber')
    with pytest.raises(chain.RpcStopped, match='run cap'):
        first.call('eth_blockNumber')
    first.close()
    second = chain.Session(tmp_path)
    second.call('eth_blockNumber')
    second.call('eth_blockNumber')
    with pytest.raises(chain.RpcStopped, match='day cap'):
        second.call('eth_blockNumber')
    second.close()
    assert chain.Session(tmp_path).totals()['campaign'][0] == 5


def test_a_transport_failure_ends_the_run_but_a_contract_answer_does_not(tmp_path, monkeypatch):
    calls = []

    class Flaky(Chain):
        def call(self, method, params=None):
            calls.append(method)
            raise RuntimeError('RPC transport error')
    monkeypatch.setattr(rpc_module, 'RpcClient', lambda *a, **k: Flaky())
    session = chain.Session(tmp_path)
    with pytest.raises(rpc_module.RpcReverted):
        session.contract_read(rpc_module.POSITION_MANAGER, 'getPayout(uint256,uint256)', [1, 1_000_000], 5)
    assert session.stopped is None
    for _ in range(2):
        with pytest.raises(chain.RpcStopped):
            session.call('eth_blockNumber')
    assert calls == ['eth_blockNumber'] and not session.latch.exists()
