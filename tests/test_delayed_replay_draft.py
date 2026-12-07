"""The delayed-replay draft may change how quotes are observed, never what is traded or how capital is allocated."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def load(name):
    return yaml.safe_load((ROOT / 'config' / name).read_text())


def test_delayed_replay_draft_keeps_the_frozen_blocks_and_stays_a_draft():
    old, new = load('preregistration_prospective_1.yaml'), load('preregistration_delayed_replay_1.yaml')
    for key in ('strategies', 'controls', 'portfolios', 'weights', 'hypotheses'):
        assert new[key] == old[key], key
    for key in ('primary', 'secondary', 'exploratory_separate_cohort', 'excluded'):
        assert new['universe'][key] == old['universe'][key], key
    for key in ('latency_seconds', 'window_seconds'):
        assert new['observation_protocol']['execution'][key] == old['observation_protocol']['execution'][key]
    assert new['status'] == 'DRAFT' and 'NOT real-time' in new['label']
