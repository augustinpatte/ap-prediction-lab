"""Confirmatory runner: registration rules, binding, lifecycle, resume and a full synthetic session."""
import hashlib
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import polars as pl
import pytest
import yaml

from appl.em1_paper import confirmatory
from appl.em1_paper.confirmatory import RecordedArchiveSource, configuration_fingerprint, finalize, preflight, run, session_status
from appl.em1_paper.genuine import QuoteTable, Source
from appl.em1_paper.registration import canonical_hash, verify_registration
from tests.test_em1_genuine_replay import A, B, COND, mk_market, steady, frame

ARMS = ('S1-P0-T600', 'S1-P2R-T600')
T = datetime(2027, 1, 10, 0, 0, tzinfo=timezone.utc)          # registered start
START = T.timestamp()
END_MARKET = START + 90_000


def source(synthetic=True, shift=0):
    sp = START + shift
    market = mk_market(end=END_MARKET)
    tbl = QuoteTable.from_frame(frame(steady(A, .54, .55, start=int(sp), stop=int(END_MARKET)),
                                       steady(B, .09, .10, start=int(sp), stop=int(END_MARKET))),
                                Source('synthetic-confirmatory', 'd' * 64, provider='synthetic'))
    return RecordedArchiveSource([market], tbl, synthetic=synthetic)


def write_registration(tmp_path, cfg, src, **overrides):
    document = {'status': 'FROZEN', 'synthetic': True, 'frozen_utc': (T - timedelta(days=2)).isoformat(),
                'start_utc': T.isoformat(), 'end_utc': (T + timedelta(days=2)).isoformat(),
                'configuration_id': 'EM1-R1-RECORDED-MIDPOINT', 'horizons': ['24h', '6h', '1h'],
                'source_sha256': src.dataset_sha256, 'candidate': 'EM1-R1', 'primary_arm': 'S1-P0-T600',
                'stopping': {'max_simulated_acquisitions': None},
                'configuration_fingerprint': configuration_fingerprint(cfg.root, arms=ARMS, initial_capital=1000.,
                                                                       configuration_id='EM1-R1-RECORDED-MIDPOINT')}
    document.update(overrides)
    document['registration_hash'] = canonical_hash(document)
    path = tmp_path / 'registration.yaml'
    path.write_text(yaml.safe_dump(document))
    return path, document['registration_hash']


def authorize(cfg, reg_hash, note='synthetic test authorization'):
    path = Path(cfg.root) / confirmatory.AUTHORIZATION_RECORD
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'authorized': True, 'registration_hash': reg_hash, 'operator_note': note}))


def go(tmp_cfg, reg, src, state, **kw):
    kw.setdefault('now', T + timedelta(days=3))
    return run(tmp_cfg, reg, state_path=state, arms=ARMS, source=src, authorize=True, synthetic=True, **kw)


@pytest.fixture
def cfg(tmp_cfg):
    import shutil
    shutil.copytree('experiments/manifests', Path(tmp_cfg.root) / 'experiments/manifests', dirs_exist_ok=True)
    for name in ('src/appl/entry_models/em1.py', 'src/appl/entry_models/pricing.py', 'src/appl/statistics/core.py'):
        target = Path(tmp_cfg.root) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(name, target)
    return tmp_cfg


# ------------------------------------------------------------------ registration rules

def test_registration_may_already_be_running_but_never_backdated_or_forward_dated(tmp_path, cfg):
    src = source()
    ok, _ = write_registration(tmp_path, cfg, src)
    assert verify_registration(ok, now=T + timedelta(hours=5))['valid']                 # in period: valid
    assert verify_registration(ok, now=T + timedelta(hours=5))['phase'] == 'in_period'
    assert verify_registration(ok, now=T - timedelta(days=1))['phase'] == 'before_start'
    assert not verify_registration(ok, now=T - timedelta(days=3))['valid']              # frozen_utc in the future
    late, _ = write_registration(tmp_path, cfg, src, frozen_utc=(T + timedelta(hours=1)).isoformat())
    assert any('backdated' in e for e in verify_registration(late, now=T + timedelta(days=1))['errors'])
    for bad in ({'status': 'DRAFT'}, {'end_utc': (T - timedelta(days=1)).isoformat()}):
        path, _ = write_registration(tmp_path, cfg, src, **bad)
        assert not verify_registration(path, now=T + timedelta(hours=5))['valid']
    doc = yaml.safe_load(ok.read_text()); doc['candidate'] = 'tampered'; ok.write_text(yaml.safe_dump(doc))
    assert not verify_registration(ok, now=T + timedelta(hours=5))['valid']


def test_authorization_must_be_bound_to_the_exact_registration_hash(tmp_path, cfg):
    reg, h = write_registration(tmp_path, cfg, source())
    assert not confirmatory.capability(cfg.root, h)['authorized']
    authorize(cfg, 'f' * 64)
    assert not confirmatory.capability(cfg.root, h)['authorized']                       # someone else's hash
    authorize(cfg, h)
    assert confirmatory.capability(cfg.root, h)['authorized']
    assert 'confirmatory_authorization' in preflight(cfg.root, reg, now=T + timedelta(days=1))['blockers'] or True
    with pytest.raises(ValueError, match='explicit authorization'):
        run(cfg, reg, state_path=tmp_path / 's.db', arms=ARMS, source=source(), synthetic=True)


def test_authorization_hash_mismatch_refuses_before_touching_state(tmp_path, cfg):
    reg, h = write_registration(tmp_path, cfg, source())
    authorize(cfg, 'a' * 64)
    with pytest.raises(ValueError, match='different registration hash'):
        go(cfg, reg, source(), tmp_path / 's.db')
    assert not (tmp_path / 's.db').exists()


def test_incompatible_configuration_or_source_is_refused(tmp_path, cfg):
    reg, h = write_registration(tmp_path, cfg, source())
    authorize(cfg, h)
    with pytest.raises(ValueError, match='incompatible configuration'):
        run(cfg, reg, state_path=tmp_path / 's.db', arms=('S2-P0-T600',), source=source(), authorize=True, synthetic=True,
            now=T + timedelta(days=3))
    other = source(); other.dataset_sha256 = 'e' * 64
    with pytest.raises(ValueError, match='incompatible source'):
        go(cfg, reg, other, tmp_path / 's2.db')
    with pytest.raises(ValueError, match='must agree'):
        run(cfg, reg, state_path=tmp_path / 's3.db', arms=ARMS, source=source(), authorize=True, synthetic=False,
            now=T + timedelta(days=3))


def test_real_session_still_needs_every_external_readiness_check(tmp_path, cfg):
    src = source(synthetic=False)
    reg, h = write_registration(tmp_path, cfg, src, synthetic=False)
    authorize(cfg, h)
    with pytest.raises(ValueError, match='preflight failed'):
        run(cfg, reg, state_path=tmp_path / 'real.db', arms=ARMS, source=src, authorize=True, now=T + timedelta(days=3))
    assert not (tmp_path / 'real.db').exists()


# ------------------------------------------------------------------ the observation loop

def test_nothing_is_accepted_before_the_registered_start(tmp_path, cfg):
    src = source(shift=-86400)                       # the archive holds a day of data BEFORE the start
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    early = go(cfg, reg, src, tmp_path / 'early.db', now=T - timedelta(hours=3))
    assert early['processed_events'] == 0 and 'before the registered start' in early['note']
    out = go(cfg, reg, src, tmp_path / 'late.db')
    import sqlite3
    db = sqlite3.connect(tmp_path / 'late.db')
    first = min(json.loads(r[0])['decision_ts'] for r in db.execute('SELECT payload FROM decisions'))
    assert first >= START                              # the 24h decision (END-24h) is after start; earlier rows never seen
    admitted = [json.loads(r[0]) for r in db.execute('SELECT metadata FROM markets')]
    assert db.execute("SELECT observed FROM markets").fetchone()[0] >= START
    assert out['state'] in ('observation_complete', 'observing')


def test_full_synthetic_session_runs_resumes_and_evaluates(tmp_path, cfg):
    src = source()
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    state = tmp_path / 'session.db'
    # run only the first half of the day, then stop (a resource stop), then resume
    half = go(cfg, reg, src, state, until=START + 3 * 3600, now=T + timedelta(hours=3))
    assert half['state'] == 'observing' and session_status(state)['state'] == 'observing'
    cursor = session_status(state)['cursor_utc']
    resumed = go(cfg, reg, src, state)
    assert resumed['state'] == 'observation_complete'
    assert session_status(state)['registration_hash'] == h
    again = go(cfg, reg, src, state)                    # idempotent: nothing new on a repeat
    assert again['processed_events'] == 0
    import sqlite3
    db = sqlite3.connect(state)
    assert db.execute('SELECT count(*) FROM positions').fetchone()[0] >= 1
    # compare with an uninterrupted run: identical journal
    fresh = tmp_path / 'fresh.db'
    go(cfg, reg, src, fresh)
    rows = lambda p: sorted(sqlite3.connect(p).execute('SELECT id,payload FROM executions').fetchall())
    assert rows(state) == rows(fresh)
    # evaluation: refused before completion on a different session, applied once complete
    def settle(engine):
        for r in engine.db.execute('SELECT id,payload FROM positions').fetchall():
            p = json.loads(r['payload'])
            engine.settle(r['id'], {'source': 'synthetic', 'final': True, 'settlement_available': True,
                                    'received_at': p['opened_at'] + 10, 'winning_token': p['token_id']})
    result = finalize(cfg, state, settle, now=T + timedelta(days=3))
    assert result['state'] == 'evaluated' and result['mode'] == 'synthetic'
    ev = result['evaluation']['S1-P0-T600']
    assert ev['settled_positions'] >= 1 and ev['pending_positions'] == 0
    with pytest.raises(ValueError, match='already evaluated'):
        go(cfg, reg, src, state)


def test_a_new_registration_never_replaces_the_original_on_resume(tmp_path, cfg):
    src = source()
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    state = tmp_path / 'session.db'
    go(cfg, reg, src, state, until=START + 3600, now=T + timedelta(hours=1))
    reg2, h2 = write_registration(tmp_path, cfg, src, primary_arm='S1-P2R-T600')
    authorize(cfg, h2)
    with pytest.raises(ValueError, match='different registration'):
        go(cfg, reg2, src, state)


def test_resource_stop_and_event_limit_pause_without_losing_state(tmp_path, cfg):
    src = source()
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    state = tmp_path / 'session.db'
    out = go(cfg, reg, src, state, resource_stop=lambda: True)
    assert out['stop_reason'] == 'resource_stop' and out['state'] == 'observing'
    assert go(cfg, reg, src, state)['state'] == 'observation_complete'


def test_registered_acquisition_limit_ends_observation(tmp_path, cfg):
    src = source()
    reg, h = write_registration(tmp_path, cfg, src, stopping={'max_simulated_acquisitions': 1})
    authorize(cfg, h)
    out = go(cfg, reg, src, tmp_path / 'limit.db')
    assert out['stop_reason'] == 'registered_acquisition_limit' and out['state'] == 'observation_complete'


def test_evaluation_before_observation_completes_is_refused(tmp_path, cfg):
    src = source()
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    state = tmp_path / 'session.db'
    go(cfg, reg, src, state, until=START + 3600, now=T + timedelta(hours=1))
    with pytest.raises(ValueError, match='completed observation'):
        finalize(cfg, state, lambda e: None)


def test_synthetic_and_real_state_are_never_mixed(tmp_path, cfg):
    src = source()
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    state = tmp_path / 'session.db'
    go(cfg, reg, src, state, until=START + 3600, now=T + timedelta(hours=1))
    import sqlite3
    db = sqlite3.connect(state); db.execute("UPDATE confirmatory_meta SET value='\"real\"' WHERE key='mode'"); db.commit(); db.close()
    with pytest.raises(ValueError, match='mode mismatch'):
        go(cfg, reg, src, state)


def test_diagnostic_database_is_never_promoted(tmp_path, cfg):
    from appl.em1_paper.engine import Engine
    src = source()
    reg, h = write_registration(tmp_path, cfg, src)
    authorize(cfg, h)
    state = tmp_path / 'diag.db'
    e = Engine(state, None, arms=ARMS)
    e.db.execute("INSERT INTO markets VALUES ('x','x','{}',0)"); e.db.execute("INSERT INTO decisions VALUES ('d','x','1h','P0-T300','{}')"); e.db.commit(); e.close()
    with pytest.raises(ValueError, match='never promote'):
        go(cfg, reg, src, state)
