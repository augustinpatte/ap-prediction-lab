"""Load config/prospective.yaml. Pure data; no side effects."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[3]
SETTINGS_FILE = 'config/prospective.yaml'
TIERS = {'primary': 0, 'secondary': 1, 'exploratory': 2}


def load(root: Path = ROOT) -> dict:
    s = yaml.safe_load((Path(root) / SETTINGS_FILE).read_text())
    u = s['universe']
    categories = {c: t for t, key in (('primary', 'primary'), ('secondary', 'secondary'), ('exploratory', 'exploratory')) for c in u[key]}
    if set(u['tag_map']) != set(categories):
        raise ValueError('tag_map must cover exactly the primary, secondary and exploratory categories')
    s['_category_tier'] = {c: TIERS[t] for c, t in categories.items()}
    s['_state_dir'] = Path(root) / s['state_dir']
    return s


def tier_of(settings: dict, category: str) -> int:
    return settings['_category_tier'][category]


SCIENCE_OBSERVATION_KEYS = ('decision_lead_seconds', 'exec_poll_interval_seconds', 'exec_window_seconds', 'max_book_age_seconds', 'min_lead_seconds')


def science_hash(settings: dict) -> str:
    """Hash of the parts of the settings that define the experiment (universe, strategies, portfolios, observation protocol).
    Quotas, retention, reliability and discovery sizes are operational and may be tuned without touching the registration."""
    body = {k: settings[k] for k in ('universe', 'strategies', 'portfolios')} | {'observation': {k: settings['observation'][k] for k in SCIENCE_OBSERVATION_KEYS}}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()
