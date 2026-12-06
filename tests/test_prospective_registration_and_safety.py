"""Registration draft and freeze, the owner's holdout amendment, the forecast, and the structural safety of the new package."""
import hashlib
import json
import re
from pathlib import Path

import pytest
import yaml

from appl.multi_strategy import holdout_identity as H
from appl.prospective import forecast, gate, registered, registration, settings as cfg
from appl.prospective import simulation as sim

ROOT = Path(__file__).resolve().parents[1]
S = cfg.load(ROOT)
PKG = ROOT / 'src/appl/prospective'


def test_holdout_amendment_is_recorded_hashed_and_only_tightens():
    doc = yaml.safe_load((ROOT / 'config/amendment_holdout_identity_1.yaml').read_text())
    body = {k: v for k, v in doc.items() if k != 'amendment_hash'}
    assert doc['amendment_hash'] == hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()
    assert doc['change']['temporal_margin_days'] == H.END_MARGIN_DAYS == 2
    assert doc['results_seen']['holdout_opened'] is False and doc['effect_on_registered_rules']['loosens_anything'] is False
    assert doc['effect_on_registered_rules']['audit_criteria_edited'] is False


@pytest.fixture(scope='module')
def draft():
    return registration.build_draft(ROOT, S, registered.load(ROOT, S))


def test_draft_registration_states_what_was_seen_and_is_not_in_force(draft):
    assert draft['status'] == 'DRAFT' and 'No prospective observation' in draft['results_seen_when_written']
    assert draft['hypotheses']['H1_primary']['strategy'] == 'EM1' and draft['hypotheses']['H2_primary']['strategy'] == 'CAL60-30D'
    assert draft['interim_reporting']['no_significance_testing'] is True and 'never reset' in draft['portfolios']['no_reset']
    assert draft['unit_of_inference'].startswith('event cluster') and draft['weights'].startswith('w = 10 / (10 +')
    assert draft['cohorts']['initial']['days'] == 30 and draft['cohorts']['extension_60']['days'] == 60 and draft['cohorts']['extension_90']['days'] == 90
    assert draft['strategies']['config_hashes']['EM1'] and set(draft['strategies']['priority']) == {'EM1', 'CAL60-30D'}
    assert draft['sample_size_planning']['provisional_clusters_needed_single_test']['3pct_net_advantage'] == 1794      # read from the power file, not typed
    assert draft['protected_holdout']['end_margin_days'] == 2 and draft['protected_holdout']['opened'] is False


def test_the_committed_draft_is_not_frozen_and_cannot_open_the_gate():
    state = gate.registration_state(ROOT, S['registration_file'])
    assert state['frozen'] is False
    with pytest.raises(gate.CollectionRefused):
        gate.require_open(ROOT, S)


def test_freezing_stamps_a_hash_once_and_any_later_edit_is_detected(draft, tmp_path):
    path = tmp_path / 'r.yaml'
    path.write_text(yaml.safe_dump(draft, sort_keys=False))
    h = registration.freeze(path)
    assert gate.registration_state(tmp_path, 'r.yaml')['frozen'] is True
    with pytest.raises(SystemExit, match='already frozen'):
        registration.freeze(path)
    doc = yaml.safe_load(path.read_text())
    assert doc['registration_hash'] == h
    doc['hypotheses']['H1_primary']['strategy'] = 'B1-FAV-BENCH'            # an edit after the freeze
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    assert 'does not match' in gate.registration_state(tmp_path, 'r.yaml')['reason']


def test_forecast_is_generated_from_files_and_fits_the_project_caps():
    f = forecast.build(ROOT, S)
    assert f['expenditure_usd'] == 0 and set(f['cases']) == {'central', 'high'}
    for case in f['cases'].values():
        for days, h in case['horizon'].items():
            assert h['fits_cumulative_download'] and h['fits_storage'] and h['fits_daily_download_cap'] and h['fits_collector_daily_limits'], (days, h)
    assert f['inputs']['bytes_per_book_request_measured'] == 66841 and 'UNMEASURED' in ' '.join(f['assumptions'])
    assert 'FORECAST' in forecast.render(f)


def test_the_simulation_cannot_open_a_network_connection(tmp_path):
    import socket
    from appl.multi_strategy.strategies import FavouriteBenchmark
    from no_network import NoNetwork
    with NoNetwork() as guard:
        life, *_ = sim.simulate(ROOT, tmp_path / 's', {'B1-FAV-BENCH': FavouriteBenchmark()}, hours=20)
        life.kill()
        with pytest.raises(OSError):
            socket.create_connection(('example.com', 443), timeout=1)
        assert guard.attempts == 1                                          # only the deliberate probe
    import socket as s2
    assert s2.create_connection.__module__ == 'socket'                      # restored


def test_the_package_has_no_network_library_and_only_the_read_only_client_talks_out():
    banned = re.compile(r'^\s*(import|from)\s+(httpx|requests|urllib\.request|urllib3|aiohttp|websockets|http\.client)\b', re.M)
    for path in PKG.glob('*.py'):
        assert not banned.search(path.read_text()), path.name
    assert 'self.client.get_json' in (PKG / 'fetcher.py').read_text()          # the injected read-only client is the only way out
    for forbidden in ('.post(', '.put(', '.delete(', '.patch(', 'private_key', 'signing', 'Authorization'):
        for path in PKG.glob('*.py'):
            assert forbidden not in path.read_text(), (path.name, forbidden)


def test_the_launch_template_is_marked_not_installed_and_the_run_command_exits_cleanly_when_gated():
    text = (ROOT / 'scripts/launchd/com.appl.prospective.plist.template').read_text()
    assert 'NOT INSTALLED' in text and 'No background daemons' in text and '<key>SuccessfulExit</key><false/>' in text
    import subprocess, sys
    out = subprocess.run([sys.executable, str(ROOT / 'scripts/prospective.py'), 'run', '--hours', '1'], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0 and 'COLLECTION REFUSED' in out.stdout
