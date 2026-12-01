"""Registration, frozen parameters, lead orientation and C5 reuse. Reads only files already in the repository."""
import json
import shutil
from pathlib import Path

import pytest
import yaml

from appl.entry_models.pricing import price_ceiling
from appl.multi_strategy import registration, runner
from appl.multi_strategy.freeze import CELL_MAP
from appl.v3.leads import LEADS

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope='module')
def frozen():
    return json.loads((ROOT / registration.FROZEN_FILE).read_text())


def test_registration_verifies_in_the_repository():
    doc = registration.verify(ROOT)
    assert doc['status'] == 'FROZEN' and doc['outcomes_seen'] is False and doc['results_seen'] is False


def clone(tmp_path):
    for rel in (registration.PREREG_FILE, registration.FROZEN_FILE, 'config/preregistration_em1_economic.yaml'):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(ROOT / rel, tmp_path / rel)
    return tmp_path


@pytest.mark.parametrize('what', ['registration_text', 'frozen_parameters', 'em1_registration'])
def test_tampering_with_any_frozen_input_is_refused(tmp_path, what):
    root = clone(tmp_path)
    if what == 'registration_text':
        p = root / registration.PREREG_FILE
        p.write_text(p.read_text().replace('RETROSPECTIVE', 'PROSPECTIVE', 1))
    elif what == 'frozen_parameters':
        p = root / registration.FROZEN_FILE
        d = json.loads(p.read_text())
        d['cells']['CAL60-30D']['frequency'] = 0.9
        p.write_text(json.dumps(d))
    else:
        p = root / 'config/preregistration_em1_economic.yaml'
        d = yaml.safe_load(p.read_text())
        d['registration_hash'] = '0' * 64
        p.write_text(yaml.safe_dump(d))
    with pytest.raises(SystemExit):
        registration.verify(root)


def test_lead_orientation_matches_the_original_definition(frozen):
    for sid, lead in CELL_MAP.items():
        h, side, lo, hi = LEADS[lead]
        c = frozen['cells'][sid]
        assert (c['horizon'], c['side'], c['lo'], c['hi']) == (h, side, lo, hi), sid
        assert c['frequency'] > c['mean_price']                      # positive signed gap: the NAMED contract won more often than priced


def test_signed_gap_in_the_reconstruction_is_frequency_minus_price_for_every_lead():
    r = json.loads((ROOT / 'reports/multi_strategy_economic/historical_lead_reconstruction.json').read_text())
    for name, lead in r['leads'].items():
        assert lead['sign_check']['diff_est_equals_freq_minus_mean_q'] and lead['direction_established']
        assert lead['training_pool_gap'] > 0 and lead['mirror_cell_same_observations']['gap'] < 0      # mirror has the opposite sign by construction
        assert lead['economic_direction'] == 'BUY the named contract' and lead['original_economic_rule_frozen'] is False


def test_c5_frozen_parameters_equal_the_preserved_v2_betas(frozen):
    kept = json.loads((ROOT / 'experiments/results/v2_calibration.json').read_text())['model_parameters']
    for kind in ('logistic', 'hierarchical'):
        assert frozen['c5'][kind]['beta'] == kept[f'1h|{kind}']
        assert frozen['c5'][kind]['verified_reuse'] is True
        assert frozen['c5'][kind]['training']['split'] == 'development'


def test_all_registered_strategies_rebuild_and_calibrated_favourites_cannot_reach_their_regions(frozen):
    strategies = runner.build_strategies(frozen, bundle=None)
    assert set(strategies) == {'CAL60-30D', 'CAL70-24H', 'CAL70-6H', 'FAV90', 'FAV98', 'C5-LOGISTIC-1H', 'C5-HIER-1H', 'B1-FAV-BENCH'}
    for sid, lo in (('FAV90', 0.875), ('FAV98', 0.975)):
        c = frozen['cells'][sid]
        ceiling = price_ceiling(c['frequency'], c['se'], c['k'], 0.01)
        assert ceiling < lo, f'{sid}: the conservative ceiling {ceiling} reaches the region; a high win rate alone is not an edge'


def test_a_cell_with_a_perfect_record_still_has_a_wide_margin(frozen):
    c = frozen['cells']['FAV98']
    assert c['frequency'] == 1.0 and c['se'] > 0.03


def test_freeze_reads_only_pre_cutoff_training_data_and_no_sealed_or_consumed_outcome_file():
    src = (ROOT / 'src/appl/multi_strategy/freeze.py').read_text()
    for banned in ('priceset_a2', 'a2_consumed', 'data/protected', 'final'):
        assert banned not in src.replace("'V2 sealed final period", '').replace('final period', '')
    assert "CUTOFF_UTC = '2026-10-01'" in src


def test_no_em_dash_in_new_written_content():
    dash = '—'
    for p in list((ROOT / 'src/appl/multi_strategy').glob('*.py')) + [ROOT / registration.PREREG_FILE, ROOT / 'scripts/multi_strategy_pilot.py']:
        assert dash not in p.read_text(), p
