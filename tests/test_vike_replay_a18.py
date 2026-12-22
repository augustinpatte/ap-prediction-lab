"""Amendment REPLAY-1-A18: the Fahrenheit interior slug with the unit on both bounds, the record of what a universe could not read, the
split by parser regime and the status of each run. Every identifier here is made up; no network."""
from __future__ import annotations

import json
from datetime import date
from pathlib import Path

import pytest
import yaml

from appl.ingestion.http import AccessRefused
from appl.vike_research import (binding, cli, client as C, outcome, preflight, replay, replay_eval, rules, sample, storage, store,
                                weather)
from test_settlement_v2 import cid_of, tokens_of
from test_vike_replay import DAY, MONTHS, T, World, description, lab, passed_preflight, run  # noqa: F401  (lab is a fixture)

ROOT = Path(__file__).resolve().parents[1]
quiet = lambda *_: None
DAY9 = date(2026, 12, 9)


# --- 1. the grammar --------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('text, expected', [
    ('56f-57f', (56, 57, 'f')), ('0f-1f', (0, 1, 'f')), ('100f-101f', (100, 101, 'f')),
    ('neg-5f-neg-4f', (-5, -4, 'f')), ('neg-1f-0f', (-1, 0, 'f')), ('neg-2f-3f', (-2, 3, 'f'))])
def test_an_interior_range_with_the_unit_on_both_bounds_is_read(text, expected):
    assert sample.parse_bracket(text) == expected


@pytest.mark.parametrize('text, expected', [
    ('56-57f', (56, 57, 'f')), ('neg-5-neg-4f', (-5, -4, 'f')), ('neg-1-0f', (-1, 0, 'f')),
    ('55forbelow', (None, 55, 'f')), ('neg-3forbelow', (None, -3, 'f')), ('74forhigher', (74, None, 'f')), ('neg-3forhigher', (-3, None, 'f')),
    ('10c', (10, 10, 'c')), ('neg-2c', (-2, -2, 'c')), ('neg-1corbelow', (None, -1, 'c')), ('12corhigher', (12, None, 'c')),
    ('52-53c', (52, 53, 'c'))])
def test_every_form_accepted_before_is_read_as_before(text, expected):
    assert sample.parse_bracket(text) == expected


@pytest.mark.parametrize('text', [
    '56f-57c', '56c-57f', '56c-57c',                       # mixed units, and the new shape in Celsius
    '57f-56f', '56f-56f', 'neg-4f-neg-5f', '1f-neg-1f',    # reversed or equal bounds
    '56f-57forbelow', '56f-57forhigher', '56forbelow-57f',  # a tail word on a range
    '56f-57', '56f-', 'f-57f', '56f57f', '56f--57f', '56f-57f-58f', '56f-to-57f', '56F-57F', ' 56f-57f', '56f-57f\n', 'neg-f', ''])
def test_anything_else_stays_unknown(text):
    with pytest.raises(ValueError, match='unknown temperature bracket'):
        sample.parse_bracket(text)


@pytest.mark.parametrize('brackets', [
    ['55forbelow'] + [f'{lo}f-{lo + 1}f' for lo in range(56, 74, 2)] + ['74forhigher'],
    ['neg-7forbelow', 'neg-6f-neg-5f', 'neg-4f-neg-3f', 'neg-2f-neg-1f', '0f-1f', '2forhigher']])
def test_both_bounds_are_inside_so_the_ranges_cover_every_degree_once(brackets):
    ranges = [sample.parse_bracket(b)[:2] for b in brackets]
    assert sample.partition_ok(ranges)
    dist = {'mu': (ranges[0][1] + ranges[-1][0]) / 2, 'sigma': 3.0, 'n_sigma': 60}
    total = sum(weather.bracket_probability(dist, lo, hi)[0] for lo, hi in ranges)
    assert total == pytest.approx(1.0, abs=0.01)           # probabilities are clipped to [0.001, 0.999]
    lo, hi = ranges[1]
    z = lambda x: weather.phi((x - dist['mu']) / dist['sigma'])
    assert weather.bracket_probability(dist, lo, hi)[0] == pytest.approx(max(0.001, z(hi + 0.5) - z(lo - 0.5)))


# --- 2. a universe with the new form, and what it records ------------------------------------------------------------------------
BRACKETS = ('49forbelow', '50f-51f', '52f-53f', '54forhigher', '56f-to-57f', '10c')


def fahrenheit(day: date, index: int):
    cid = cid_of(2, base=day.toordinal(), arity=11, index=index)
    return {'condition_id': cid, 'slug': f'highest-temperature-in-testville-on-{MONTHS[day.month - 1]}-{day.day}-{day.year}-{BRACKETS[index]}',
            'token_ids': tokens_of(cid), 'end_date': (sample.decision_ts(day) - 7200) * 1000, 'neg_risk': 1, 'tick_size': 0.01}


def f_description(day: date):
    return description(day, unit='Fahrenheit')


class FahrenheitWorld(World):
    def answer(self, url, params):
        path = url.split('/v1/polymarket/')[1]
        if path == 'markets' and params['query'].startswith('highest'):
            self.calls.append(path)
            rows = [fahrenheit(d, i) for d in self.days for i in range(len(BRACKETS))]
            return sorted(rows, key=lambda r: (-r['end_date'], r['condition_id']))
        if path.startswith('markets/'):
            for d in self.days:
                if path.split('/')[1] in {fahrenheit(d, i)['condition_id'] for i in range(len(BRACKETS))}:
                    self.calls.append(path)
                    return [{'condition_id': path.split('/')[1], 'description': f_description(d), 'event_id': 7_000_000 + d.toordinal()}]
        return super().answer(url, params)


@pytest.fixture
def fahrenheit_lab(lab, monkeypatch):
    pinned = {'testville': {'station': 'TEST', 'unit': 'f', 'template_sha256': rules.parse(f_description(DAY9))['template_sha256']}}
    monkeypatch.setattr(rules, 'baseline', lambda: pinned)
    lab['world'] = FahrenheitWorld([DAY9])
    monkeypatch.setattr(replay.time, 'time', lambda: T - 3_000.0)          # the test clock: received before the instant
    return lab


def test_the_new_form_is_admitted_and_the_universe_records_what_it_could_not_read(fahrenheit_lab):
    out = run(fahrenheit_lab, T - 3_600)
    snap = json.loads(replay.snapshot_path(T).read_text())
    wx = sorted((r['lo'] if r['lo'] is not None else -999, r['hi']) for r in snap['rows'] if r['study'] == 'weather')
    assert wx == [(-999, 49), (50, 51), (52, 53), (54, None)]             # tails and both interiors
    assert snap['bracket_grammar'] == 'REPLAY-1-A18'
    assert {x['bracket'] for x in snap['weather_listing']} == set(BRACKETS)
    bad = {x['bracket']: x for x in snap['rejected_brackets']}
    assert {b: x['reason'] for b, x in bad.items()} == {'56f-to-57f': 'unknown_temperature_bracket', '10c': 'unit_conflicts_with_rules'}
    x = bad['56f-to-57f']
    assert (x['city'], x['decision_date'], x['obs_date'], x['cid']) == ('testville', '2026-12-08', '2026-12-09',
                                                                        fahrenheit(DAY9, 4)['condition_id'])
    assert snap['received'] > 0
    allowed = {'cid', 'slug', 'city', 'decision_date', 'obs_date', 'bracket', 'lo', 'hi', 'unit', 'reason'}
    assert all(set(x) == allowed for x in snap['weather_listing'])         # no price, quote or outcome
    assert out['next_snapshot']['rejected_brackets'] == 2
    assert 'UNREADABLE temperature brackets: 2' in Path(out['report']).read_text()
    status, problems, _ = outcome.classify(out)
    assert status == outcome.INCOMPLETE and '2 temperature brackets' in problems[0]


# --- 3. regimes ------------------------------------------------------------------------------------------------------------------
def test_an_older_universe_is_pre_amendment_and_is_replayed_as_it_was_taken(lab):
    lab['world'] = World([date(2026, 12, 9), date(2026, 12, 10)])
    run(lab, T - 3_600)
    path = replay.snapshot_path(T)
    old = {k: v for k, v in json.loads(path.read_text()).items() if k not in ('bracket_grammar', 'weather_listing', 'rejected_brackets')}
    old['received'] = T - 3_000                                            # as the universes taken before A18 look
    path.write_text(json.dumps(old))
    assert replay.regime_boundary() is None
    before = store.sha(path)
    out = run(lab, T + 3_600)                                              # replays T, snapshots the next instant with the new parser
    assert out['instants']['2026-12-08']['verdict'] == 'replay' and store.sha(path) == before
    boundary = replay.regime_boundary()
    assert boundary == T + DAY
    assert (replay.regime(T, boundary), replay.regime(T + DAY, boundary), replay.regime(T, None)) == ('pre_A18', 'post_A18', 'pre_A18')
    text = Path(out['report']).read_text()
    assert 'post_A18 starts from the instant of 2026-12-09' in text and 'Instants replayed: pre 1, post 0' in text


def position(t, payoff, event):
    return {'cid': f'c{t}', 'side': 'A', 't': t, 'price': 0.1, 'shares': 100.0, 'payoff': payoff, 'event_id': event, 'cost': 10.1}


def test_the_split_adds_up_and_carries_no_test(lab):
    replay.DIR.mkdir(parents=True, exist_ok=True)
    (replay.DIR / f'universe_{T + DAY}.json').write_text(json.dumps({'instant': T + DAY, 'bracket_grammar': 'REPLAY-1-A18', 'rows': []}))
    held = [position(T, 1.0, 'a'), position(T + DAY, 0.0, 'b'), position(T + 2 * DAY, None, 'c')]
    parts = replay_eval.split(held, lambda p: p['t'])
    assert [len(parts[n]) for n in ('pre_A18', 'post_A18')] == [1, 2]
    pre, post = replay_eval.money(parts['pre_A18']), replay_eval.money(parts['post_A18'])
    assert pre['net_settled_usd'] == pytest.approx(89.9) and post['net_settled_usd'] == pytest.approx(-10.1)
    assert post['positions'] == 2 and post['settled'] == 1
    assert not {'p', 'p_two_sided', 'lo', 'hi'} & (set(pre) | set(post))


def test_the_split_of_a_result_file_has_no_p_value_or_interval():
    row = {'cid': '0xa', 'event_id': 'e', 't': T, 'p': 0.1, 'p:W1': 0.2, 'p:C1': None, 'p:EM1': 0.15, 'p:EM2-MF-0': 0.12, 'study': 'weather'}
    got = replay_eval.loss_differences(replay_eval.frame_of([row], {'0xa': (1.0,)}), 'W1')
    assert set(got) == {'rows', 'events', 'log_loss', 'brier'} and got['rows'] == 1 and got['log_loss'] < 0
    assert replay_eval.loss_differences(replay_eval.frame_of([], {}), 'W1') == {'rows': 0, 'events': 0}


# --- 4. how a run ended ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('out, status', [
    ({'next_snapshot': {'status': 'taken'}}, outcome.SUCCESS),
    ({'instants': {'d': {'verdict': 'replay'}}, 'next_snapshot': {'status': 'already taken'}}, outcome.SUCCESS),
    ({'settlement': {'due': 3, 'verified': 1, 'complete': True}, 'next_snapshot': {'status': 'already taken'}}, outcome.SETTLEMENT_ONLY),
    ({'settlement': {'due': 0}, 'next_snapshot': {'status': 'already taken'}}, outcome.NO_OP),
    ({'settlement': {'due': 0}, 'next_snapshot': {'status': 'the registered campaign is over'}}, outcome.NO_OP),
    ({'stopped': {'next_snapshot': 'replay daily cap reached'}}, outcome.QUOTA),
    ({'stopped': {'instants': 'quota exhausted (3 remaining, reserve 25)'}}, outcome.QUOTA),
    ({'settlement': {'stopped': 'RPC run cap reached: 20000 requests'}}, outcome.QUOTA),
    ({'errors': {'instants': 'BudgetExceeded: daily download cap reservation unavailable'}}, outcome.QUOTA),
    ({'stopped': {'instants': 'replay 1 window: refused (HTTP 429)'}}, outcome.REFUSAL),
    ({'settlement': {'stopped': 'RPC refused: HTTP 403'}}, outcome.REFUSAL),
    ({'next_snapshot': {'status': 'taken', 'incomplete': 'a provider refusal is on record; nothing more is requested'}}, outcome.REFUSAL),
    ({'stopped': {'next_snapshot': 'active storage ceiling: 9.99 GB used'}}, outcome.STORAGE),
    ({'stopped': {'instants': 'x: failed ConnectError [Errno 61] Connection refused'}}, outcome.INCOMPLETE),
    ({'instants': {'d': {'verdict': 'replay', 'partial': True}}}, outcome.INCOMPLETE),
    ({'next_snapshot': {'status': 'TOO LATE: received after the instant'}}, outcome.INCOMPLETE),
    ({'next_snapshot': {'status': 'NOT written: no temperature market is listed yet'}}, outcome.INCOMPLETE),
    ({'errors': {'evaluation': 'KeyError: x'}, 'stopped': {'instants': 'quota'}}, outcome.ERROR)])
def test_each_way_of_ending_has_its_status(out, status):
    got = outcome.classify(out, blocks=[])
    assert got[0] == status
    assert bool(got[1]) == (outcome.EXIT[status] != 0)                     # a non-zero code always says why


def test_a_refusal_on_record_is_said_at_every_run_and_exit_codes_differ():
    assert outcome.classify({'settlement': {'due': 0}}, blocks=['weather data refused: W1 off'])[0] == outcome.REFUSAL
    failing = [outcome.EXIT[s] for s in (outcome.ERROR, outcome.BLOCKED, outcome.QUOTA, outcome.REFUSAL, outcome.STORAGE, outcome.INCOMPLETE)]
    assert 0 not in failing and 2 not in failing and len(set(failing)) == len(failing)


def command(monkeypatch, now):
    preflight.OUT.write_text(json.dumps(passed_preflight()))
    real = getattr(replay.run, 'real', replay.run)

    def at():
        return real(now=now, progress=quiet)
    at.real = real
    monkeypatch.setattr(replay, 'run', at)
    monkeypatch.setattr(replay.time, 'time', lambda: float(now))           # so a snapshot is stamped by the test clock
    return cli.main(['replay'])


def ends(capsys):
    got = capsys.readouterr()
    lines = got.out.splitlines()
    assert lines[0].startswith('REPLAY START 20') and lines[0].endswith('Z')
    assert lines[-1].startswith('REPLAY END 20') and 'status=' in lines[-1] and 'exit=' in lines[-1]
    return lines[-1], got.err


def test_the_command_prints_start_and_end_and_a_second_run_is_not_an_error(lab, monkeypatch, capsys):
    lab['world'] = World([DAY9])
    assert command(monkeypatch, T - 3_600) == 0
    line, err = ends(capsys)
    assert 'status=SUCCESSFUL_REPLAY exit=0' in line and err == ''
    assert command(monkeypatch, T - 3_500) == 0
    assert 'status=NOTHING_TO_DO exit=0' in ends(capsys)[0]


def test_a_refusal_ends_with_its_code_and_is_not_retried(lab, monkeypatch, capsys):
    class Refusing(World):
        def answer(self, url, params):
            self.calls.append('refused')
            raise AccessRefused('HTTP 403 for url')
    lab['world'] = Refusing([DAY9])
    assert command(monkeypatch, T - 3_600) == outcome.EXIT[outcome.REFUSAL]
    line, err = ends(capsys)
    assert 'status=PROVIDER_REFUSAL' in line and 'status=PROVIDER_REFUSAL' in err
    assert lab['world'].calls == ['refused']
    assert command(monkeypatch, T - 3_500) == outcome.EXIT[outcome.REFUSAL]
    assert lab['world'].calls == ['refused']                               # nothing more was asked


def test_a_quota_stop_and_a_storage_stop_have_their_codes(lab, monkeypatch, capsys, tmp_path):
    lab['world'] = World([DAY9])
    lab['world'].fail_after = 0
    assert command(monkeypatch, T - 3_600) == outcome.EXIT[outcome.QUOTA]
    assert 'status=QUOTA_STOP' in ends(capsys)[0]
    full = storage.Guard(tmp_path, ceiling=1, margin=10)
    real = C.Vike
    monkeypatch.setattr(replay, 'Vike', lambda phase: real(phase, cfg=object(), state=tmp_path, transport_factory=lab['factory'],
                                                           storage=full))
    assert command(monkeypatch, T - 3_600) == outcome.EXIT[outcome.STORAGE]
    assert 'status=STORAGE_STOP' in ends(capsys)[0]


@pytest.mark.parametrize('raised, status', [(ZeroDivisionError('boom'), outcome.ERROR), (store.Busy('another replay is running'), outcome.BLOCKED),
                                            (store.Corrupted('a journal changed'), outcome.BLOCKED),
                                            (binding.Incompatible('differs'), outcome.BLOCKED), (preflight.Blocked('not run'), outcome.BLOCKED)])
def test_a_run_that_cannot_happen_still_prints_its_end(monkeypatch, capsys, raised, status):
    def fail():
        raise raised
    monkeypatch.setattr(replay, 'run', fail)
    assert cli.main(['replay']) == outcome.EXIT[status]
    assert f'status={status}' in ends(capsys)[0]


# --- 5. the amendment and the binding --------------------------------------------------------------------------------------------
def test_the_amendment_says_that_interim_results_had_been_seen():
    doc = yaml.safe_load((ROOT / 'reports/vike_replay_readiness/registration_amendments.yaml').read_text())
    a = next(x for x in doc['amendments'] if x['id'] == 'REPLAY-1-A18')
    assert a['written_utc'] == '2026-12-22' and 'HAD been observed' in a['results_seen_when_written']
    assert {'parser', 'prospective_only', 'regimes', 'why_representation_only', 'binding'} <= set(a['change'])


def test_the_binding_it_replaces_is_kept_and_the_earlier_journals_stay_acceptable():
    manifest = json.loads(binding.MANIFEST.read_text())
    old = [s for s in manifest['superseded'] if s['superseded_by_amendment'] == 'REPLAY-1-A18']
    assert [s['fingerprint'] for s in old] == ['1ff71e0cd4bfef1858af941ec435c0e2e3ae9ab7b8ceba2da53508b6fdffbbf3']
    assert old[0]['commit'].startswith('f0ef68e') and binding.check() != old[0]['fingerprint']
    binding.check_journals([{'date': 'd', 'binding': s['fingerprint']} for s in manifest['superseded']])
