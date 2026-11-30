"""Fail-closed confirmatory orchestration path.

The runner exists so readiness is no longer blocked by a missing capability. It
still refuses to execute unless the registration is frozen, the readiness gate
passes every external-evidence check, and the operator supplies explicit
authorization. Diagnostic databases are never promoted.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.em1_paper.readiness import check_readiness

AUTHORIZATION_RECORD = 'data/confirmatory_authorization.json'


def verify_registration(path):
    """Validate a frozen, future-dated registration and its canonical hash."""
    try:
        document = yaml.safe_load(Path(path).read_text())
    except (OSError, yaml.YAMLError) as exc:
        return {'valid': False, 'errors': [f'registration unreadable: {type(exc).__name__}']}
    errors = []
    if not isinstance(document, dict):
        return {'valid': False, 'errors': ['registration is not a mapping']}
    if document.get('status') != 'FROZEN':
        errors.append('registration is not FROZEN')
    recorded = document.get('registration_hash')
    canonical = json.dumps({key: value for key, value in document.items() if key != 'registration_hash'},
                           sort_keys=True, default=str).encode()
    if recorded != hashlib.sha256(canonical).hexdigest():
        errors.append('registration hash does not match canonical content')
    start = document.get('start_utc')
    if isinstance(start, str):
        try:
            start = datetime.fromisoformat(start.replace('Z', '+00:00'))
        except ValueError:
            errors.append('invalid start_utc')
            start = None
    if not isinstance(start, datetime) or start.tzinfo is None or start <= datetime.now(timezone.utc):
        errors.append('registration start must be a future timezone-aware instant')
    return {'valid': not errors, 'errors': errors,
            'document': document if not errors else None,
            'registration_hash': recorded if not errors else None}


def capability(root):
    """Report whether the runner exists and whether a session is authorized."""
    authorization = Path(root) / AUTHORIZATION_RECORD
    authorized = False
    if authorization.exists():
        try:
            record = json.loads(authorization.read_text())
            authorized = (record.get('authorized') is True and isinstance(record.get('registration_hash'), str)
                          and isinstance(record.get('operator_note'), str))
        except (OSError, ValueError):
            authorized = False
    return {'implemented': True, 'authorized': authorized,
            'authorization_record': AUTHORIZATION_RECORD,
            'note': 'Implementation alone does not authorize a confirmatory session.'}


def preflight(root, registration_path):
    """Combine readiness and registration checks without starting any session."""
    readiness = check_readiness(root)
    registration = verify_registration(registration_path)
    capability_state = capability(root)
    blockers = list(readiness['blockers'])
    if not registration['valid']:
        blockers.append('registration')
    if not capability_state['authorized']:
        blockers.append('confirmatory_authorization')
    return {'ready': not blockers, 'blockers': blockers, 'readiness': readiness,
            'registration': registration, 'capability': capability_state}


def run(cfg, registration_path, *, state_path, arms, initial_capital=1000., authorize=False):
    """Start a confirmatory session only when every gate passes.

    The actual observation source is intentionally not opened here. A caller
    must supply a registered point-in-time stream through the replay path; this
    function refuses to synthesize data or promote a diagnostic database.
    """
    if authorize is not True:
        raise ValueError('confirmatory session requires explicit authorization')
    pre = preflight(cfg.root, registration_path)
    if not pre['ready']:
        raise ValueError('confirmatory preflight failed: ' + ', '.join(pre['blockers']))
    state = Path(state_path)
    if state.exists():
        raise ValueError('confirmatory state already exists; never overwrite or promote it')
    state.parent.mkdir(parents=True, exist_ok=True)
    from appl.em1_paper.engine import Engine
    from appl.entry_models.em1 import Bundle
    manifest = json.loads(cfg.path('experiments', 'manifests', 'frozen_v3_candidates.json').read_text())
    engine = Engine(state, Bundle.from_state(manifest['body']['entry_model']),
                    arms=arms, initial_capital=initial_capital, strict_observations=True)
    engine.db.executescript('''
        CREATE TABLE IF NOT EXISTS confirmatory_registration
            (registration_hash TEXT PRIMARY KEY, started REAL NOT NULL, payload TEXT NOT NULL);
    ''')
    with engine.db:
        engine.db.execute('INSERT INTO confirmatory_registration VALUES (?,?,?)',
                          (pre['registration']['registration_hash'], datetime.now(timezone.utc).timestamp(),
                           json.dumps({'registration': pre['registration']['document'],
                                       'preflight': pre['readiness']}, sort_keys=True, default=str)))
    engine.close()
    return {'status': 'initialized', 'state': str(state),
            'registration_hash': pre['registration']['registration_hash'],
            'note': 'Session initialized empty; observation ingestion remains the caller responsibility.'}
