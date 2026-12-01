"""Amendment A1 (TARGET50 and the accounting replay): registered separately, hash-bound, before any outcome access."""
import hashlib
import json
import shutil
from pathlib import Path

import pytest
import yaml

from appl.em1_paper import allocation as A
from appl.multi_strategy import amendment, registration, runner

from ms_fixture import copy_registration

REPO = Path(__file__).resolve().parents[1]


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@pytest.fixture()
def root(tmp_path):
    r = tmp_path / 'root'
    copy_registration(r)
    return r


def test_amendment_is_separate_and_leaves_the_base_registration_byte_identical(root):
    before = sha(root / registration.PREREG_FILE)
    h = amendment.write(root)
    assert sha(root / registration.PREREG_FILE) == before                      # base hash, strategies and frozen parameters untouched
    doc = amendment.verify(root)
    assert doc['amendment_hash'] == h and doc['results_seen'] is False and doc['outcomes_seen'] is False
    base = yaml.safe_load((root / registration.PREREG_FILE).read_text())
    assert doc['amends']['registration_hash'] == base['registration_hash']
    assert doc['amends']['entry_thresholds_changed'] is False and doc['amends']['historical_lead_orientation_changed'] is False


def test_amendment_registers_the_owner_parameters_from_the_executed_constants(root):
    amendment.write(root)
    doc = amendment.verify(root)
    t = doc['target50']
    assert (t['target_fraction'], t['limits']['position_fraction_of_equity'], t['limits']['event_fraction_of_equity'],
            t['limits']['related_group_fraction_of_equity']) == (.5, .05, .05, .10) == (A.TARGET_FRACTION, A.POSITION_FRACTION, A.EVENT_FRACTION, A.GROUP_FRACTION)
    assert t['initial_target_committed_acquisition_cost_usd'] == 500 and 'NEW EXPERIMENTAL' in t['limits']['status']
    assert doc['portfolios']['independent_initial_capital_usd'] == 1000 and doc['portfolios']['shared_capital'] is False
    covered = doc['portfolios']['target50']['applies_to']
    assert {'EM1', 'FAV90', 'FAV98', 'CAL70-24H', 'B1-FAV-BENCH'} <= set(covered)   # FAV rules are included, not forced to trade
    assert 'inactive' in t['event_identity']['consequence'].lower()


def test_amendment_cannot_be_registered_twice_or_after_outcomes_exist(root, tmp_path):
    amendment.write(root)
    with pytest.raises(SystemExit, match='already exists'):
        amendment.write(root)
    other = tmp_path / 'other'
    copy_registration(other)
    (other / 'data/multi_strategy').mkdir(parents=True)
    (other / 'data/multi_strategy/proof_cache.jsonl').write_text('{"key": "x"}\n')
    with pytest.raises(SystemExit, match='can no longer be registered'):
        amendment.write(other)


def test_verify_refuses_a_missing_edited_or_mismatched_amendment(root, monkeypatch):
    with pytest.raises(SystemExit, match='not registered'):
        amendment.verify(root)
    amendment.write(root)
    path = root / amendment.AMENDMENT_FILE
    text = path.read_text()
    path.write_text(text.replace('target_fraction: 0.5', 'target_fraction: 0.6'))
    with pytest.raises(SystemExit, match='hash does not match'):
        amendment.verify(root)
    path.write_text(text)
    amendment.verify(root)
    monkeypatch.setattr(A, 'POSITION_FRACTION', .10)                           # executed constant drifts from the registered one
    with pytest.raises(SystemExit, match='differ from the registered'):
        amendment.verify(root)


def test_verify_refuses_when_journals_were_frozen_before_the_amendment(root):
    amendment.write(root)
    jr = root / 'data/multi_strategy/journal_record.json'
    jr.parent.mkdir(parents=True, exist_ok=True)
    jr.write_text(json.dumps({'written_utc': '1999-01-01T00:00:00+00:00'}))
    with pytest.raises(SystemExit, match='BEFORE amendment A1'):
        amendment.verify(root)
    jr.write_text(json.dumps({'written_utc': '2999-01-01T00:00:00+00:00'}))
    amendment.verify(root)


def test_every_strategy_gets_one_target_arm_and_the_state_sensitivity_is_not_multiplied():
    for sid in ('EM1', 'CAL70-24H', 'FAV98', 'B1-FAV-BENCH', 'C5-HIER-1H'):
        arms = runner.arms_for(sid, 'first_row_in_window')
        assert arms.count(runner.TARGET_ARM) == 1 and runner.REFERENCE_ARM in arms
        assert runner.TARGET_ARM not in runner.arms_for(sid, 'state_in_force')
    assert set(runner.EM1_ARMS) <= set(runner.arms_for('EM1', 'first_row_in_window'))        # EM1-specific comparisons preserved
