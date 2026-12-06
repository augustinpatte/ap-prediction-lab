"""Selector, store and gate of the prospective system. All synthetic; nothing here touches a network."""
import gzip
import json
import time

import pytest
import yaml

from appl.em1_paper.engine import HORIZONS
from appl.multi_strategy import holdout_identity as H
from appl.prospective import gate, selector, settings as cfg
from appl.prospective import simulation as sim
from appl.prospective.collector import Collector
from appl.prospective.store import Store
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
S = cfg.load(ROOT)
T0 = sim.T0


def events(markets=None, now=T0):
    clock = sim.SimClock(now)
    return sim.SimExchange(clock, markets).list_events()


def select(**kw):
    return selector.select_universe(events(), S, observed=T0, registry=sim.protected_registry(), **kw)


# ------------------------------------------------------------------------------------------------------------------ selector
def test_excluded_tag_beats_any_other_tag_and_unmapped_events_are_out_of_universe():
    ev = {'tags': [{'slug': 'politics'}, {'slug': 'nfl'}]}
    assert selector.classify_category(ev, S) == (None, 'excluded_category')
    assert selector.classify_category({'tags': [{'slug': 'esports'}]}, S) == (None, 'excluded_category')
    assert selector.classify_category({'tags': [{'slug': 'bitcoin'}, {'slug': 'economy'}]}, S) == (None, 'excluded_category')   # crypto never enters
    assert selector.classify_category({'tags': [{'slug': 'gardening'}]}, S) == (None, 'out_of_universe')
    assert selector.classify_category({'tags': []}, S) == (None, 'no_event_tags')


def test_best_tier_wins_when_an_event_has_tags_from_several_tiers():
    assert selector.classify_category({'tags': [{'slug': 'weather'}, {'slug': 'economy'}]}, S) == ('economy', None)
    assert selector.classify_category({'tags': [{'slug': 'movies'}, {'slug': 'weather'}]}, S) == ('pop-culture', None)
    assert selector.classify_category({'tags': [{'slug': 'weather'}]}, S) == ('weather', None)


def test_universe_counts_every_exclusion_and_keeps_weather_as_its_own_tier():
    records, counts = select()
    ids = {r['market']['id']: r['market'] for r in records}
    assert sim.cid(6) not in ids and sim.cid(8) not in ids and sim.cid(10) not in ids      # sports, protected series, unsupported mapping
    assert counts['excluded_category'] == 1 and counts['settlement_unsupported_token_mapping'] == 1 and counts['holdout:related:slug_family'] == 1
    assert ids[sim.cid(7)]['tier'] == 2 and ids[sim.cid(1)]['tier'] == 0
    assert [r['market']['tier'] for r in records] == sorted(r['market']['tier'] for r in records)      # primary categories are polled first
    assert all(r['market']['event_identity'] == 'gamma_event_id' for r in records)


def test_decision_instants_use_the_scheduled_end_as_observed_and_match_the_engine_arithmetic():
    end = T0 + 80 * 3600
    got = dict(selector.schedule(end, T0))
    assert got == {h: end - s for h, s in HORIZONS.items() if end - s > T0}
    assert set(got) == {'72h', '24h', '6h', '1h'}
    assert [h for h, _ in selector.schedule(end, T0, min_lead=10 * 3600)] == ['24h', '6h', '1h']      # an instant closer than min_lead to first sight is not scheduled


def test_a_market_with_no_future_instant_and_a_previously_studied_one_are_refused():
    late = [m for m in sim.default_markets() if m['i'] == 1]
    ev = sim.SimExchange(sim.SimClock(T0 + 36 * 3600), late).list_events()
    assert selector.select_universe(ev, S, observed=T0 + 36 * 3600)[1] == {'no_future_decision_instant': 1}
    consumed = {'conditions': [sim.cid(1)]}
    assert selector.select_universe(events(), S, observed=T0, consumed=consumed)[1]['previously_studied'] == 1
    assert selector.select_universe(events(), S, observed=T0, consumed={'events': ['2']})[1]['previously_studied'] == 1
    assert selector.select_universe(events(), S, observed=T0, consumed={'tokens': [sim.toks(3)[1]]})[1]['previously_studied'] == 1


def test_protected_identity_and_margin_are_enforced_by_the_selector():
    reg = H.ProtectedRegistry(conditions={sim.cid(2)}, events={'3'})
    records, counts = selector.select_universe(events(), S, observed=T0, registry=reg)
    assert counts['holdout:identity:condition'] == 1 and counts['holdout:identity:event'] == 1
    assert H.END_MARGIN_DAYS == 2                                           # owner decision 2026-12-06
    import datetime
    def ts(*a):
        return datetime.datetime(*a, tzinfo=datetime.timezone.utc).timestamp()
    def verdict(end, observed):
        market = [dict(m, end=end) for m in sim.default_markets() if m['i'] == 1]
        ev = sim.SimExchange(sim.SimClock(observed), market).list_events()
        recs, counts = selector.select_universe(ev, S, observed=observed, registry=sim.protected_registry())
        return len(recs), counts
    assert verdict(ts(2026, 11, 17, 12), ts(2026, 11, 16, 12))[1].get('holdout:date:scheduled_end_in_window_or_margin') == 1   # 2 days after the window
    assert verdict(ts(2026, 11, 18, 12), ts(2026, 11, 17, 12))[0] == 1                                                         # outside the margin


def test_objectivity_is_a_preference_stratum_and_the_rule_text_is_fingerprinted():
    a = selector.rule_fingerprint({'description': 'text', 'resolutionSource': 'https://x'})
    b = selector.rule_fingerprint({'description': 'text', 'resolutionSource': ''})
    c = selector.rule_fingerprint({'description': '', 'resolutionSource': ''})
    d = selector.rule_fingerprint({'description': 'text changed', 'resolutionSource': 'https://x'})
    assert (a['objectivity'], b['objectivity'], c['objectivity']) == ('objective', 'standard', 'thin')
    assert a['rule_sha256'] != d['rule_sha256'] and a['rule_sha256'] == selector.rule_fingerprint({'description': 'text', 'resolutionSource': 'https://x'})['rule_sha256']


# ---------------------------------------------------------------------------------------------------------------------- store
@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / 'state')
    yield s
    s.close()


def record(i=1, end=T0 + 50 * 3600, rule='r'):
    m = {'id': sim.cid(i), 'end': end, 'tier': 0, 'category': 'politics', 'tokens': sim.toks(i)}
    return {'market': m, 'rule': {'rule_sha256': rule, 'description': 'd', 'resource': '', 'resolution_source': '', 'objectivity': 'standard'}}


def test_market_history_versions_end_and_rule_changes_with_time(store):
    assert store.upsert_market(record(), T0) == 'new'
    assert store.upsert_market(record(), T0 + 10) == 'unchanged'
    assert store.upsert_market(record(end=T0 + 60 * 3600), T0 + 20) == 'end_changed'
    assert store.upsert_market(record(end=T0 + 60 * 3600, rule='r2'), T0 + 30) == 'rule_changed'
    rows = store.db.execute('SELECT observed,end_ts,rule_sha256 FROM market_versions ORDER BY observed').fetchall()
    assert [(r[0], r[2]) for r in rows] == [(T0, 'r'), (T0 + 20, 'r'), (T0 + 30, 'r2')]
    assert store.first_seen(sim.cid(1)) == T0


def test_scheduling_twice_schedules_once_and_a_changed_end_supersedes_only_pending_tasks(store):
    rec = record()
    first = store.sync_decision_tasks(rec, T0, S)
    assert store.sync_decision_tasks(rec, T0 + 5, S)['created'] == 0 and first['created'] == 3          # 24h, 6h, 1h
    t = store.db.execute("SELECT key FROM tasks WHERE horizon='6h'").fetchone()[0]
    store.finish(t, 'done', None, T0)
    moved = record(end=T0 + 60 * 3600)
    r = store.sync_decision_tasks(moved, T0 + 10, S)
    assert r['superseded'] == 2 and r['created'] == 2                                                   # the finished 6h decision is never redone
    statuses = {r['horizon']: r['status'] for r in store.db.execute("SELECT horizon,status FROM tasks WHERE status!='superseded'")}
    assert statuses == {'6h': 'done', '24h': 'pending', '1h': 'pending'}


def test_frontier_never_passes_an_unresolved_observation(store):
    store.add_task('a', 'decision', sim.cid(1), '24h', None, T0 + 100, T0 + 115, 0)
    assert store.frontier(T0 + 50) == T0 + 50
    assert store.frontier(T0 + 500) == T0 + 100
    store.finish('a', 'done', None, T0 + 110)
    assert store.frontier(T0 + 500) == T0 + 500


def row(token='t', ts=T0, task='k', **kw):
    return {'obs_id': f'{token}:{int(ts * 1000)}:{task}', 'token': token, 'condition': sim.cid(1), 'ts_ms': int(ts * 1000) - 50, 'local_ts_ms': int(ts * 1000), 'bid': .3, 'ask': .31,
            'bid_size': 10, 'ask_size': 10, 'bids': [[.3, 10]], 'asks': [[.31, 10]], 'task': task} | kw


def test_duplicate_observation_is_recorded_once_and_a_torn_final_line_is_ignored(store):
    assert store.record_observation(row()) is True and store.record_observation(row()) is False
    day = next((store.dir / 'obs').glob('*.jsonl'))
    with day.open('a') as f:
        f.write('{"obs_id": "torn", "tok')                          # a crash in the middle of a write
    assert [r['obs_id'] for r in store.iter_observations()] == [row()['obs_id']]
    # written to disk but never indexed (crash between the two steps): loading deduplicates the file line
    with day.open('a') as f:
        f.write('\n' + json.dumps(row()) + '\n')
    assert len(list(store.iter_observations())) == 1


def test_compaction_gzips_finished_days_only_after_verification(store):
    store.record_observation(row(ts=T0))
    store.record_observation(row(ts=T0 + 2 * 86400, task='later'))
    done = store.compact(T0 + 2 * 86400 + 100, 1)
    assert len(done) == 1 and list((store.dir / 'obs').glob('*.jsonl.gz')) and len(list((store.dir / 'obs').glob('*.jsonl'))) == 1
    assert len(list(store.iter_observations())) == 2
    gz = next((store.dir / 'obs').glob('*.jsonl.gz'))
    assert json.loads(gzip.open(gz, 'rt').readline())['obs_id'] == row()['obs_id']


def test_usage_and_gaps_persist(store):
    store.add_usage(T0, requests=3, nbytes=900)
    store.add_usage(T0 + 5, requests=1, nbytes=100, errors=1)
    assert store.usage_today(T0 + 10) == {'requests': 4, 'bytes': 1000, 'errors': 1, 'requests_this_hour': 4}
    gid = store.open_gap(T0, 'network_interrupted')
    assert store.gap_overlapping(T0 + 5, T0 + 9) == 'network_interrupted'
    store.close_gap(gid, T0 + 20)
    assert store.gap_overlapping(T0 + 30, T0 + 40) is None


# ------------------------------------------------------------------------------------------------------------------------- gate
def test_the_real_project_gate_is_closed_today():
    with pytest.raises(gate.CollectionRefused):
        gate.require_open(ROOT, S)


def test_registration_must_be_frozen_and_hash_matching(tmp_path):
    (tmp_path / 'config').mkdir()
    reg = {'id': 'X', 'status': 'DRAFT', 'body': 1}
    p = tmp_path / 'config' / 'r.yaml'
    p.write_text(yaml.safe_dump(reg))
    assert gate.registration_state(tmp_path, 'config/r.yaml')['frozen'] is False
    frozen = dict(reg, status='FROZEN', frozen_utc='2026-12-06T00:00:00+00:00')
    frozen['registration_hash'] = gate.registration_hash(frozen)
    p.write_text(yaml.safe_dump(frozen))
    assert gate.registration_state(tmp_path, 'config/r.yaml')['frozen'] is True
    frozen['body'] = 2
    p.write_text(yaml.safe_dump(frozen))
    assert 'does not match' in gate.registration_state(tmp_path, 'config/r.yaml')['reason']
    future = dict(reg, status='FROZEN', frozen_utc='2999-01-01T00:00:00+00:00')
    future['registration_hash'] = gate.registration_hash(future)
    p.write_text(yaml.safe_dump(future))
    assert gate.registration_state(tmp_path, 'config/r.yaml')['frozen'] is False


def test_a_valid_permission_record_alone_is_not_enough_and_a_refusal_latch_blocks(tmp_path):
    import hashlib
    s = dict(S, _state_dir=tmp_path / 'state')
    (tmp_path / 'config').mkdir()
    (tmp_path / 'reports/em1_operational').mkdir(parents=True)
    record_ = {'diagnostic_scope_verified': True, 'diagnostic_scope_evidence': {
        'scope': 'automated_public_gamma_clob_research_current_jurisdiction', 'authority': 'provider', 'reference_https': 'https://example.invalid/answer',
        'sha256': hashlib.sha256(b'x').hexdigest(), 'reviewed_utc': '2026-12-06T00:00:00+00:00'}}
    (tmp_path / 'reports/em1_operational/access_policy_audit.json').write_text(json.dumps(record_))
    with pytest.raises(gate.CollectionRefused, match='registration'):
        gate.require_open(tmp_path, s)                                       # permission yes, frozen registration no
    reg = {'id': 'X', 'status': 'FROZEN', 'frozen_utc': '2026-12-06T00:00:00+00:00', 'universe': {'settings_science_sha256': 'stale'}}
    reg['registration_hash'] = gate.registration_hash(reg)
    (tmp_path / S['registration_file']).parent.mkdir(parents=True, exist_ok=True)
    (tmp_path / S['registration_file']).write_text(yaml.safe_dump(reg))
    with pytest.raises(gate.CollectionRefused, match='differs from the frozen registration'):
        gate.require_open(tmp_path, s)                                       # the experiment definition changed after freezing
    reg['universe']['settings_science_sha256'] = cfg.science_hash(s)
    reg['registration_hash'] = gate.registration_hash(reg)
    (tmp_path / S['registration_file']).write_text(yaml.safe_dump(reg))
    ev = gate.require_open(tmp_path, s)
    assert ev['registration_hash'] == reg['registration_hash']
    tuned = dict(s, quota=dict(s['quota'], max_requests_per_day=1))            # operational tuning does not need an amendment
    assert gate.require_open(tmp_path, tuned)
    gate.record_refusal(s['_state_dir'], 'HTTP 403', time.time())
    with pytest.raises(gate.CollectionRefused, match='refusal'):
        gate.require_open(tmp_path, s)


def test_a_collector_cannot_be_built_without_gate_evidence(tmp_path):
    with pytest.raises(gate.CollectionRefused):
        Collector(ROOT, S, None, None, None, None, authorization=None)
    with pytest.raises(gate.CollectionRefused):
        Collector(ROOT, S, None, None, None, None, authorization={})
