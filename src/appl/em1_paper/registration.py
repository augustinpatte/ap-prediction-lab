"""Frozen-registration validation shared by the readiness gate and the confirmatory runner.

A registration must be FROZEN before the observation period starts, but a runner has to be able to work
during the period and resume after it has begun. So validity does not require a future start. It requires
frozen_utc <= now (never forward-dated) and frozen_utc < start_utc < end_utc (never backdated relative to the
period). Observations stamped before start_utc are refused by the runner, not by this check.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml


def canonical_hash(document):
    return hashlib.sha256(json.dumps({k: v for k, v in document.items() if k != 'registration_hash'},
                                     sort_keys=True, default=str).encode()).hexdigest()


def _instant(value, name, errors):
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value.replace('Z', '+00:00'))
        except ValueError:
            errors.append(f'invalid {name}')
            return None
    if not isinstance(value, datetime) or value.tzinfo is None:
        errors.append(f'{name} must be a timezone-aware instant')
        return None
    return value


def verify_registration(path, *, now=None):
    now = now or datetime.now(timezone.utc)
    try:
        document = yaml.safe_load(Path(path).read_text())
    except (OSError, yaml.YAMLError) as exc:
        return {'valid': False, 'errors': [f'registration unreadable: {type(exc).__name__}']}
    if not isinstance(document, dict):
        return {'valid': False, 'errors': ['registration is not a mapping']}
    errors = []
    if document.get('status') != 'FROZEN':
        errors.append('registration is not FROZEN')
    if document.get('registration_hash') != canonical_hash(document):
        errors.append('registration hash does not match canonical content')
    frozen = _instant(document.get('frozen_utc'), 'frozen_utc', errors)
    start = _instant(document.get('start_utc'), 'start_utc', errors)
    end = _instant(document.get('end_utc'), 'end_utc', errors)
    if frozen and frozen > now:
        errors.append('frozen_utc is in the future (forward-dated)')
    if frozen and start and not frozen < start:
        errors.append('registration was not frozen before the observation period starts (backdated)')
    if start and end and not start < end:
        errors.append('end_utc must follow start_utc')
    phase = None
    if start and end and not errors:
        phase = 'before_start' if now < start else ('in_period' if now <= end else 'after_end')
    return {'valid': not errors, 'errors': errors, 'document': document if not errors else None,
            'registration_hash': document.get('registration_hash') if not errors else None,
            'phase': phase, 'start': start, 'end': end}
