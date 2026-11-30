import json

import pytest
import yaml

from appl.em1_paper.confirmatory import preflight, run, verify_registration


def registration(tmp_path, **overrides):
    document = {'status': 'FROZEN', 'start_utc': '2099-01-01T00:00:00Z',
                'candidate': 'EM1-R0', 'primary_arm': 'P0-T600'}
    document.update(overrides)
    document['registration_hash'] = __import__('hashlib').sha256(
        json.dumps(document, sort_keys=True, default=str).encode()).hexdigest()
    path = tmp_path / 'registration.yaml'
    path.write_text(yaml.safe_dump(document))
    return path


def test_registration_must_be_frozen_future_dated_and_hash_matched(tmp_path):
    assert verify_registration(registration(tmp_path))['valid']
    assert not verify_registration(registration(tmp_path, status='DRAFT'))['valid']
    assert not verify_registration(registration(tmp_path, start_utc='2000-01-01T00:00:00Z'))['valid']
    path = registration(tmp_path)
    document = yaml.safe_load(path.read_text())
    document['candidate'] = 'tampered'
    path.write_text(yaml.safe_dump(document))
    assert not verify_registration(path)['valid']


def test_preflight_reports_authorization_as_a_blocker(tmp_path):
    result = preflight(tmp_path, registration(tmp_path))
    assert not result['ready']
    assert 'confirmatory_authorization' in result['blockers']
    assert result['capability']['implemented'] is True
    assert result['capability']['authorized'] is False


def test_run_requires_explicit_authorization_before_touching_state(tmp_path, tmp_cfg):
    with pytest.raises(ValueError, match='explicit authorization'):
        run(tmp_cfg, registration(tmp_path), state_path=tmp_path / 'state.db', arms=('S1-P0-T300',))
    assert not (tmp_path / 'state.db').exists()


def test_run_refuses_when_external_evidence_is_missing(tmp_path, tmp_cfg):
    with pytest.raises(ValueError, match='preflight failed'):
        run(tmp_cfg, registration(tmp_path), state_path=tmp_path / 'state.db',
            arms=('S1-P0-T300',), authorize=True)
    assert not (tmp_path / 'state.db').exists()
