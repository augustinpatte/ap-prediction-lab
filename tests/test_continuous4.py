"""CONTINUOUS-4 offline: a synthetic campaign folder in a temporary directory, fake trade feed and fake chain, no network."""
import datetime as dt
import gzip
import importlib.util
import json
import math
import plistlib

import numpy as np
import polars as pl
import pytest

from appl.config import Config
from appl.continuous4 import (ACCOUNTS, ROOT, accounts, artifacts, decide, evaluate, gates, history, integrity, runner, schedule,
                              status)
from appl.continuous4.campaign import Campaign, Unreadable, quote_frame
from appl.vike_research import binding, models, quotes, store
from appl.vike_research.client import Stop, Vike
from no_network import NoNetwork

FIRST = int(dt.datetime(2027, 1, 11, 14, tzinfo=dt.timezone.utc).timestamp())
DAY = 86_400


def token(city: int, k: int, side: int) -> str:
    return str(10_000 + 1000 * city + 10 * k + side)


def universe(t: int) -> dict:
    """Two temperature city-dates of three brackets each and two culture markets; one bracket list is incomplete."""
    rows, listing = [], []
    for c, city in enumerate(('paris', 'london')):
        date = dt.datetime.fromtimestamp(t + DAY, dt.timezone.utc).date().isoformat()
        for k in range(3):
            rows.append({'study': 'weather', 'cid': f'0x{t:x}{c}{k}', 'token_a': token(c, k, 0), 'token_b': token(c, k, 1),
                         'event_id': f'wx:{city}:{date}', 'category': 'weather', 'domain': 'weather', 'city': city, 'lo': k, 'hi': k,
                         'unit': 'C', 'station': 'X', 'obs_date': date, 'exhaustive': False, 'horizon': '24h', 't': t,
                         'end_ts': t + 22 * 3600, 'structure': 'v2_negrisk'})
            listing.append({'city': city, 'obs_date': date, 'reason': None})
        if city == 'london':
            listing.append({'city': city, 'obs_date': date, 'reason': 'unknown_temperature_bracket'})
    for k in range(2):
        rows.append({'study': 'culture', 'cid': f'0x{t:x}c{k}', 'token_a': token(5, k, 0), 'token_b': token(5, k, 1),
                     'event_id': f'ev:{k}', 'category': 'pop-culture', 'domain': 'pop-culture', 'horizon': '24h', 't': t,
                     'end_ts': t + 15 * 3600, 'structure': 'v2_negrisk'})
    return {'instant': t, 'received': t - 2 * 3600,      # as the campaign: about two hours before its instant
             'rows': rows, 'weather_listing': listing}


MIDS = [0.05, 0.93, 0.30, 0.94, 0.02, 0.55, 0.62, 0.91]


def book(tok: str, at_ms: int, mid: float) -> dict:
    bid, ask = round(mid - 0.005, 3), round(mid + 0.005, 3)
    return {'event_type': 'book', 'token_id': tok, 'ts': str(at_ms), 'local_ts': str(at_ms), 'seq': '1', 'status': '',
            'bids': json.dumps([[bid, 500.0]]), 'asks': json.dumps([[ask, 500.0]]), 'best_bid': str(bid), 'best_ask': str(ask)}


def make_instant(root, t: int, verdict: str = 'replay', tamper: float = 0.0) -> None:
    """One campaign instant written the way the campaign writes it: universe, window page, index, journal."""
    state = root / 'data/vike_expanded'
    replay_dir = state / 'replay'
    snap = universe(t)
    store.write_once(replay_dir / f'universe_{t}.json', snap)
    events = []
    for r, mid in zip(snap['rows'], MIDS):
        for tok, m in ((r['token_a'], mid), (r['token_b'], 1 - mid)):
            events += [book(tok, t * 1000 - 5_000, m), book(tok, t * 1000 + 610_000, m)]
    tokens = [x for r in snap['rows'] for x in (r['token_a'], r['token_b'])]
    params = {'token_ids': ','.join(tokens), 'from_ms': str((t - quotes.BEFORE_S) * 1000), 'to_ms': str((t + quotes.AFTER_S) * 1000),
              'limit': '50000'}
    page = Campaign(root)._page(params)
    page.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(page, 'wt') as f:
        json.dump({'body': {'events': events, 'has_more': False}}, f)
    with (state / 'windows.jsonl').open('a') as f:
        f.write(json.dumps({'t': t, 'tokens': tokens, 'complete': True, 'rows': len(events)}) + '\n')
    record = {'instant': t, 'date': str(dt.datetime.fromtimestamp(t, dt.timezone.utc).date()), 'verdict': verdict,
              'universe_sha256': None, 'binding': 'campaign-binding', 'partial': False}
    if verdict == 'replay':
        got, complete, _ = Campaign(root).events(t, set(tokens))
        frame = quote_frame(snap['rows'], t, got, complete)
        nan = pl.lit(float('nan'))
        frame = models.add_fixed(frame.with_columns(nan.alias('p:W1'), nan.alias('se:W1')))
        rows = [{k: (None if isinstance(v, float) and not math.isfinite(v) else v) for k, v in r.items()}
                for r in frame.iter_rows(named=True)]
        keep = ('cid', 'study', 'p', 'bid', 'ask', 'b_bid', 'b_ask') + tuple(f'{x}:{m}' for m in ('W1', 'C1', 'EM1', 'EM2-MF-0')
                                                                          for x in ('p', 'se'))
        record['rows'] = [{k: r.get(k) for k in keep} for r in rows]
        if tamper:
            record['rows'][0]['p'] += tamper
        record['universe_sha256'] = store.sha(replay_dir / f'universe_{t}.json')
    store.append_journal(replay_dir, record)


def campaign_folder(tmp_path, instants=(FIRST,), **kw) -> Campaign:
    root = tmp_path / 'campaign'
    for i, t in enumerate(instants):
        make_instant(root, t, **(kw if i == 0 else {}))
    log = tmp_path / 'replay.log'
    log.write_text('')
    return Campaign(root, log)


class Feed:
    """A trade every hour for eight days, deterministic."""
    bytes_downloaded, max_retries = 100, 0

    def __init__(self, calls):
        self.calls, self.last_quota, self.last_notes = calls, {}, {}

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def get_json(self, url, params):
        self.calls.append(params)
        assert params['event_type'] == 'trade'
        start = int(params['from_ms'])
        return {'events': [{'event_type': 'trade', 'token_id': tok, 'ts': str(start + h * 3_600_000 + 1000),
                            'local_ts': str(start + h * 3_600_000 + 1000), 'price': str(0.2 + 0.01 * (h % 5)), 'size': '10',
                            'side': 'buy'} for tok in params['token_ids'].split(',') for h in range(24)], 'has_more': False}


def fake_vike(state, calls) -> Vike:
    vike = Vike('replay', cfg=Config(ROOT), state=state / 'vike', transport_factory=lambda label, reserve: Feed(calls), storage=None)
    vike.max_requests = history.OWN_DAILY_CAP
    vike._next_slot = 0.0
    return vike


@pytest.fixture(scope='module')
def loaded():
    return artifacts.Models()


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    from appl.vike_research import client
    monkeypatch.setattr(client, 'RATE_PER_SECOND', 1e9)


def decide_all(campaign, state, loaded, now=FIRST + DAY, calls=None):
    vike = fake_vike(state, [] if calls is None else calls)
    return runner.decide_due(campaign, state, loaded, vike, now, FIRST, 'test', None, lambda *a: None)


# -- reading the campaign ---------------------------------------------------------------------------------------------------------
def test_the_cached_page_name_is_the_campaigns_own(tmp_path):
    vike = Vike('replay', cfg=Config(ROOT), state=tmp_path, storage=None)
    params = {'token_ids': '1,2', 'from_ms': '1', 'to_ms': '2', 'limit': '50000'}
    assert Campaign(tmp_path)._page(params).name == vike.cache_path('/v1/polymarket/events', params).name


def test_a_full_instant_is_decided_offline_and_the_campaign_folder_is_byte_for_byte_unchanged(tmp_path, loaded):
    campaign = campaign_folder(tmp_path)
    before = integrity.snapshot(campaign.root)
    with NoNetwork() as net:
        out = decide_all(campaign, tmp_path / 'own', loaded)
    assert net.attempts == 0
    assert integrity.compare(before, campaign.root)['intact'] and integrity.snapshot(campaign.root)['files'] == before['files']
    record = runner.journals(tmp_path / 'own')[0]
    assert out[record['date']]['verdict'] == 'decided' and record['history'] == 'complete'
    rows = {r['cid']: r for r in record['rows']}
    assert len(rows) == 8 and all(r['scored'] and r['age_verified'] for r in rows.values())
    one = next(iter(rows.values()))
    assert {'p:S0', 'p:CT-A', 'p:CT-D', 'p:CT-E', 'trade:p:S0', 'trade:p:EM1'} <= set(one) and one['p_trade'] is not None
    assert one['p:CT-E'] is not None and one['se:CT-E'] is None
    assert set(record['positions']) == set(accounts.keys())
    assert not any('CT-E' in k for k in record['positions']) and record['positions']['weather|FAV-90-99|reference|full']
    assert record['complete_groups'] and all(g.startswith('wx:paris') for g in record['complete_groups'])


def test_a_second_run_changes_nothing(tmp_path, loaded):
    campaign, calls = campaign_folder(tmp_path), []
    decide_all(campaign, tmp_path / 'own', loaded, calls=calls)
    first = {p.name: p.read_bytes() for p in (tmp_path / 'own/instants').iterdir()}
    sent = len(calls)
    assert sent == history.DAYS and decide_all(campaign, tmp_path / 'own', loaded, calls=calls) == {}
    assert len(calls) == sent and {p.name: p.read_bytes() for p in (tmp_path / 'own/instants').iterdir()} == first


def test_decisions_are_the_same_when_computed_again(tmp_path, loaded):
    campaign = campaign_folder(tmp_path)
    decide_all(campaign, tmp_path / 'a', loaded)
    decide_all(campaign, tmp_path / 'b', loaded)
    a, b = runner.journals(tmp_path / 'a')[0], runner.journals(tmp_path / 'b')[0]
    assert all(a[k] == b[k] for k in ('rows', 'signals', 'positions', 'funnel'))


def test_instants_before_the_registration_are_never_observations(tmp_path, loaded):
    campaign = campaign_folder(tmp_path, instants=(FIRST - DAY, FIRST))
    out = decide_all(campaign, tmp_path / 'own', loaded)
    assert list(out) == ['2027-01-11'] and [r['instant'] for r in runner.journals(tmp_path / 'own')] == [FIRST]


def test_an_instant_the_campaign_missed_is_recorded_as_missed_and_never_rebuilt(tmp_path, loaded):
    campaign = campaign_folder(tmp_path, verdict='missed_older_than_24h')
    calls: list = []
    decide_all(campaign, tmp_path / 'own', loaded, calls=calls)
    record = runner.journals(tmp_path / 'own')[0]
    assert record['verdict'] == 'campaign_missed' and 'rows' not in record and not calls


def test_quotes_that_differ_from_the_campaign_journal_stop_the_instant(tmp_path, loaded):
    campaign = campaign_folder(tmp_path, tamper=0.01)
    with pytest.raises(Unreadable):
        decide_all(campaign, tmp_path / 'own', loaded)
    assert runner.journals(tmp_path / 'own') == []


def test_without_trade_history_an_instant_waits_then_is_decided_without_ct_d_and_ct_e(tmp_path, loaded):
    campaign = campaign_folder(tmp_path, instants=(FIRST, FIRST + DAY))
    (campaign.state / 'refused.json').write_text('{}')             # the campaign's refusal latch: nothing may be requested
    calls: list = []
    soon = decide_all(campaign, tmp_path / 'own', loaded, now=FIRST + 3600, calls=calls)
    assert soon['2027-01-11']['verdict'] == 'deferred' and len(soon) == 1 and runner.journals(tmp_path / 'own') == []
    decide_all(campaign, tmp_path / 'own', loaded, now=FIRST + 3 * DAY, calls=calls)
    records = runner.journals(tmp_path / 'own')
    assert len(records) == 2 and not calls and records[0]['history'].startswith('unavailable')
    for row in records[0]['rows']:                      # no trade and no earlier snapshot: the age is not shown
        assert not row['age_verified'] and row['p:CT-D'] is None and row['p:CT-E'] is None and row['p:CT-C'] is None
        assert row['p:EM1'] is not None or row['p'] < 0.02


def test_an_earlier_snapshot_is_evidence_of_a_markets_age(tmp_path):
    campaign = campaign_folder(tmp_path)
    cids = {r['cid'] for r in universe(FIRST)['rows']}
    assert campaign.listed_before(FIRST - 2 * 3600) == cids and campaign.listed_before(FIRST - DAY) == set()


# -- requests ---------------------------------------------------------------------------------------------------------------------
def test_the_request_budget_leaves_the_campaign_its_share(tmp_path):
    campaign = campaign_folder(tmp_path)
    now = FIRST + DAY
    assert history.budget_left(now, campaign, 0) == history.OWN_DAILY_CAP
    stamp = dt.datetime.fromtimestamp(now, dt.timezone.utc).isoformat()
    (campaign.state / 'requests.jsonl').write_text((json.dumps({'utc': stamp}) + '\n') * 340)
    assert history.budget_left(now, campaign, 0) == 10
    (campaign.state / 'requests.jsonl').write_text((json.dumps({'utc': stamp}) + '\n') * 399)
    assert history.budget_left(now, campaign, 0) == 0


def test_a_plan_that_does_not_fit_sends_nothing(tmp_path):
    calls: list = []
    with pytest.raises(history.NoBudget):
        history.fetch(fake_vike(tmp_path, calls), FIRST, [('1', '2')], history.DAYS - 1)
    assert not calls


def test_a_second_token_trade_is_the_mirrored_price_of_the_first_and_a_market_is_never_split(tmp_path):
    calls: list = []
    got = history.fetch(fake_vike(tmp_path, calls), FIRST, [('1', '2')], history.DAYS)
    assert list(got) == ['1'] and len(got['1']) == 2 * 24 * history.DAYS and calls[0]['token_ids'] == '1,2'
    assert {round(p, 2) for _, p, _, side in got['1'] if side == 'sell'} == {0.8, 0.79, 0.78, 0.77, 0.76}
    chunks = history.plan([(f'a{i}', f'b{i}') for i in range(120)])
    assert [len(c) for c in chunks] == [100, 100, 40] and all(c[i][1:] == c[i + 1][1:] for c in chunks for i in range(0, len(c), 2))


def test_the_campaigns_latch_stops_every_trade_request(tmp_path):
    campaign, calls = campaign_folder(tmp_path), []
    (campaign.state / 'refused.json').write_text('{}')
    got, why = runner.trade_history(fake_vike(tmp_path / 'own', calls), campaign, FIRST, universe(FIRST)['rows'], FIRST + DAY)
    assert got is None and 'refusal' in why and not calls


def test_the_history_grid_carries_the_last_trade_and_invents_nothing_before_the_first():
    stamps, prices = history.grid([(7200.0, 0.4, 1, 'buy'), (14_500.0, 0.6, 1, 'buy')], 3600, 0, 21_600)
    assert stamps.tolist() == [7200, 10_800, 14_400, 18_000, 21_600] and prices.tolist() == [0.4, 0.4, 0.4, 0.6, 0.6]
    assert history.grid([], 3600, 0, 21_600)[0].size == 0


# -- the daily run ------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('line, running', [('', False), ('REPLAY END 2027-01-12T12:00:00Z status=X exit=0\n', True)])
def test_the_run_does_nothing_until_the_campaign_has_finished_today(tmp_path, monkeypatch, line, running):
    campaign = campaign_folder(tmp_path)
    campaign.log.write_text(line)
    monkeypatch.setattr(campaign, 'running', lambda: running)
    monkeypatch.setattr(gates, 'check_binding', lambda: 'test')
    monkeypatch.setattr(gates, 'registration', lambda: {'first_instant_ts': FIRST})
    now = FIRST + DAY - 3600
    with NoNetwork() as net:
        out = runner.run(now, lambda *a: None, campaign=campaign, state=tmp_path / 'own', vike=fake_vike(tmp_path / 'own', []),
                         sleep=lambda s: None)
    assert out['deferred'] and runner.exit_code(out)[1] == 'DEFERRED' and net.attempts == 0
    assert runner.journals(tmp_path / 'own') == []


def test_a_normal_daily_run_decides_and_reports_without_any_predictive_score(tmp_path, monkeypatch):
    campaign = campaign_folder(tmp_path)
    campaign.log.write_text('REPLAY END 2027-01-12T12:00:00Z status=SUCCESSFUL_REPLAY exit=0\n')
    monkeypatch.setattr(campaign, 'running', lambda: False)
    monkeypatch.setattr(gates, 'check_binding', lambda: 'test')
    monkeypatch.setattr(gates, 'registration', lambda: {'first_instant_ts': FIRST})
    monkeypatch.setattr(runner, 'settle', lambda *a: {'due': 0})
    now = FIRST + DAY - 3600
    out = runner.run(now, lambda *a: None, campaign=campaign, state=tmp_path / 'own', vike=fake_vike(tmp_path / 'own', []))
    assert runner.exit_code(out) == (0, 'DECIDED') and out['evaluation'].startswith('not due')
    text = (tmp_path / 'own/status.md').read_text()
    assert 'Instants decided: 1' in text and 'simulated' in text and 'weather|CT-D' in text
    assert 'log_loss' not in text and not (tmp_path / 'own/reports').exists()


def test_two_runs_cannot_overlap(tmp_path, monkeypatch):
    monkeypatch.setattr(gates, 'check_binding', lambda: 'test')
    campaign = campaign_folder(tmp_path)
    with store.lock(tmp_path / 'own'), pytest.raises(store.Busy):
        runner.run(FIRST + DAY, campaign=campaign, state=tmp_path / 'own')


def test_a_changed_bound_file_blocks_the_run(tmp_path, monkeypatch):
    pinned = tmp_path / 'binding.json'
    monkeypatch.setattr(gates, 'BINDING', pinned)
    pinned.write_text(json.dumps({'files': gates.current() | {'src/appl/continuous4/decide.py': 'x'}}))
    with pytest.raises(gates.Blocked, match='decide.py'):
        gates.check_binding()


def test_the_committed_binding_matches_the_committed_files():
    assert gates.check_binding()
    assert set(binding.BOUND_FILES) <= set(gates.BOUND_FILES)


def test_the_storage_ceiling_counts_both_projects(tmp_path):
    for name, size in (('own', 60), ('other', 50)):
        (tmp_path / name).mkdir()
        (tmp_path / name / 'f').write_bytes(b'x' * size)
    guard = runner.SharedGuard(tmp_path / 'own', tmp_path / 'other', 100)
    assert guard.used() == 110
    with pytest.raises(Stop, match='ceiling'):
        guard.permit(0)


def test_every_run_is_appended_to_the_registry_failed_ones_included(monkeypatch):
    spec = importlib.util.spec_from_file_location('continuous4_cli', ROOT / 'scripts/continuous4.py')
    cli = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cli)
    seen: list = []
    monkeypatch.setattr(runner, 'registry', lambda state, entry: seen.append(entry))

    def blocked():
        raise gates.Blocked('a bound file changed')

    monkeypatch.setattr(runner, 'run', blocked)
    assert cli.run_daily() == 3 and seen == [{'stage': 'run', 'status': 'BLOCKED', 'exit': 3}]


# -- settlement and accounts ----------------------------------------------------------------------------------------------------------
def position(cid, t, price=0.9, shares=10.0, side='A', consensus=0.9, event='e'):
    fee = 0.05 * price * (1 - price)
    return {'cid': cid, 'side': side, 'token': 'tok', 'event_id': event, 't': t, 'rate': 0.05, 'price': price, 'fee': fee,
            'shares': shares, 'cost': shares * (price + fee), 'consensus': consensus, 'p_model_side': 0.95}


def proof(cid, payoff, at):
    return {cid: {'condition_id': cid, 'token_payouts': {'tok': payoff}, 'historical_available_at': at}}


def test_an_account_counts_only_settled_money_and_stresses_reprice_the_same_shares():
    held = [position('0xa', 100), position('0xb', 100)]
    got = accounts.account(held, proof('0xa', 1.0, 200), 100, 300)
    fee = 0.05 * 0.9 * 0.1
    assert got['settled'] == 1 and got['pending'] == 1 and got['net_pnl_usd'] == pytest.approx(10 * (1 - 0.9 - fee))
    assert got['stress_net_usd']['price_plus_5c'] < got['stress_net_usd']['price_plus_1c'] < got['net_pnl_usd']
    assert got['stress_net_usd']['fees_x2'] == pytest.approx(10 * (1 - 0.9 - 2 * fee))
    lost = accounts.account(held[:1], proof('0xa', 0.0, 200), 100, 300)
    assert lost['max_drawdown'] == pytest.approx(held[0]['cost'] / 1000) and lost['return_per_dollar'] == -1


def test_capital_is_reused_only_after_a_resolution_final_before_the_decision():
    held = position('0xa', 100, price=0.5, shares=999.0)
    earlier = {k: [] for k in accounts.keys()}
    earlier['weather|EM1|TARGET50|full'] = [held]
    signal = {'status': 'fillable', 'cid': '0xb', 'side': 'A', 'event_id': 'e', 'price': 0.5, 'rate': 0.05, 'size': 100.0}
    for available, opened in ((10_000, 0), (900, 1)):
        got = accounts.allocate({'weather|EM1': [signal]}, earlier, proof('0xa', 1.0, available), 1000, set())
        assert len(got['weather|EM1|TARGET50|full']) == opened and got['weather|EM1|TARGET50|matched'] == []


def test_settlement_needs_the_chain_and_respects_the_campaigns_refusal(tmp_path, monkeypatch):
    campaign = campaign_folder(tmp_path)

    class Verified:
        def __init__(self, rpc):
            pass

        def verify(self, cid, tokens):
            return {'key': cid, 'condition_id': cid, 'status': 'verified', 'token_payouts': {tokens[0]: 1.0, tokens[1]: 0.0},
                    'historical_available_at': 5}

    class Session:
        def flush(self):
            pass

    monkeypatch.setattr(runner.settlement_v2, 'Verifier', Verified)
    out = runner.verify({'0xAB': ('1', '2')}, campaign, tmp_path / 'own', Session())
    assert out['verified'] == 1 and '0xab' in runner.merged_proofs(campaign, tmp_path / 'own')
    assert not (campaign.replay / 'proofs.jsonl').exists()
    (campaign.replay / 'rpc_refused.json').write_text('{}')
    out = runner.verify({'0xCD': ('1', '2')}, campaign, tmp_path / 'own', Session())
    assert not out['complete'] and 'refusal' in out['stopped']


# -- the registration ----------------------------------------------------------------------------------------------------------------
def test_the_registration_fixes_the_first_instant_and_the_frozen_models(loaded):
    reg = gates.registration()
    assert reg['status'] == 'FROZEN' and reg['first_instant_ts'] == int(dt.datetime.fromisoformat(
        reg['first_instant_utc'].replace('Z', '+00:00')).timestamp())
    assert sorted(loaded.meta['models']) == ['CT-A', 'CT-B', 'CT-C', 'CT-D', 'S0']
    assert loaded.meta['frozen_utc'] < reg['first_instant_utc']
    bound = json.loads((ROOT / 'config/vike_replay_binding.json').read_text())['files']
    for ref in loaded.meta['campaign_artifacts'].values():
        assert bound[ref['file']] == ref['sha256']                   # the very artifacts the campaign is bound to


def test_every_requested_model_is_compared_and_ct_e_holds_no_money():
    for study, extra in (('weather', 'W1'), ('culture', 'C1')):
        assert set(ACCOUNTS[study]) >= {'B0', 'S0', 'EM1', 'EM2-MF-0', 'EM1-SPREAD1', extra, 'CT-A', 'CT-B', 'CT-C', 'CT-D'}
        assert 'CT-E' not in ACCOUNTS[study]


def test_outside_the_supported_cells_or_without_verified_age_there_is_no_acquisition(loaded):
    n = 3
    frame = pl.DataFrame({'p': [0.5] * n, 'u': [20.0, 20.0, 5000.0], 'category': ['weather', 'weather', 'weather'],
                          'age_verified': [True, False, True]}).with_columns(
        [pl.lit(float('nan')).alias(x) for x in history.F.PRICE_ANTI + history.F.PRICE_SYM + history.F.CROSS_ANTI])
    got = decide.add_models(frame, loaded, history=False)
    assert np.isfinite(got['se:CT-A'][0]) and np.isnan(got['p:CT-A'][1]) and np.isnan(got['p:CT-A'][2])
    assert np.isnan(got['p:CT-D'].to_numpy()).all()
    other = frame.with_columns(pl.Series('category', ['geopolitics'] * n))
    got = decide.add_models(other, loaded, history=True)
    assert got['p:CT-A'][0] == pytest.approx(0.5) and np.isnan(got['se:CT-A'][0])


def test_the_favourite_benchmark_buys_only_inside_the_band_at_no_more_than_the_decision_ask():
    row = {'cid': 'a', 'event_id': 'e', 't': 1, 'category': 'weather', 'p': 0.07, 'bid': 0.065, 'ask': 0.075, 'b_bid': 0.925,
           'b_ask': 0.935, 'x_ask': 0.08, 'x_ask_size': 100.0, 'x_b_ask': 0.935, 'x_b_ask_size': 100.0}
    got = decide.favourite_signals([row, row | {'cid': 'b', 'p': 0.5}, row | {'cid': 'c', 'x_b_ask': 0.94}])
    assert {s['cid']: (s['side'], s['status']) for s in got} == {'a': ('B', 'fillable'), 'c': ('B', 'price_above_ceiling')}


# -- evaluation ----------------------------------------------------------------------------------------------------------------------
def test_no_predictive_score_exists_before_the_registered_point(tmp_path, loaded):
    campaign = campaign_folder(tmp_path)
    decide_all(campaign, tmp_path / 'own', loaded)
    assert not evaluate.due(campaign, tmp_path / 'own', evaluate.NOT_BEFORE - 1)
    assert not evaluate.due(campaign, tmp_path / 'own', evaluate.NOT_BEFORE + 1)          # the campaign's tests are still open
    results = campaign.root / 'reports/vike_replay_results'
    results.mkdir(parents=True)
    for name in ('R_W.json', 'R_C.json'):
        (results / name).write_text('{}')
    assert evaluate.due(campaign, tmp_path / 'own', evaluate.NOT_BEFORE + 1)
    assert evaluate.due(campaign, tmp_path / 'own', evaluate.ANYWAY)


def test_the_evaluation_calls_a_tiny_sample_insufficient_and_keeps_aggregates_only(tmp_path, loaded):
    campaign = campaign_folder(tmp_path)
    decide_all(campaign, tmp_path / 'own', loaded)
    records = runner.journals(tmp_path / 'own')
    proofs = {r['cid']: {'token_payouts': {r['token_a']: float(r['p'] > 0.5), r['token_b']: float(r['p'] <= 0.5)},
                         'historical_available_at': FIRST + 2 * DAY} for r in records[0]['rows']}
    got = evaluate.compute(records, proofs, FIRST, FIRST + 3 * DAY)
    for family in ('predictive', 'predictive_matched', 'predictive_band_90_99', 'economic', 'economic_band_90_99'):
        assert {r['verdict'] for r in got[family].values()} <= {'insufficient', 'secondary: no verdict'}
    assert len(got['predictive']) == 18 and len(got['economic']) == len(got['economic_band_90_99']) == 20     # 16 + 2 CT-E
    assert got['scored_markets_without_a_verified_outcome'] == 0 and got['mismatch_midpoint_vs_last_trade']
    text = json.dumps(got) + evaluate.render(got)
    assert not any(r['cid'] in text for r in records[0]['rows'])


# -- the schedule ----------------------------------------------------------------------------------------------------------------------
def test_the_second_job_has_its_own_label_logs_and_hour_and_never_keeps_running():
    job = schedule.definition()
    assert job['Label'] != schedule.CAMPAIGN_LABEL and 'Continuous4' in job['StandardOutPath']
    assert job['StartCalendarInterval'] == {'Hour': 14, 'Minute': 0} and 'KeepAlive' not in job and 'RunAtLoad' not in job
    assert job['ProgramArguments'][-2:] == ['scripts/continuous4.py', 'run'] and job['WorkingDirectory'] == str(ROOT)
    assert plistlib.loads(plistlib.dumps(job)) == job
