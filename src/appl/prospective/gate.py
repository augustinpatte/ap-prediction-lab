"""The two locks on external collection, plus a refusal latch.

1. PROVIDER PERMISSION: the existing record checked by appl.em1_paper.access.require_diagnostic_access (provider-authored
   evidence with a digest). A successful HTTP response is never permission. Today the record says the terms conflict is unresolved,
   so this lock is closed.
2. FROZEN REGISTRATION: config/preregistration_prospective_1.yaml must carry status FROZEN, a frozen_utc and a registration_hash that
   matches its own body. Written BEFORE the first observation; a draft cannot start a collector.
3. REFUSAL LATCH: if the provider ever answers 401/403/451, the collector writes `refused.json` and refuses to start again until the
   owner removes the file by hand after reading the provider's answer. No retry, no workaround.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import yaml

from appl.em1_paper.access import DiagnosticAccessUnverified, require_diagnostic_access


class CollectionRefused(RuntimeError):
    """External collection is not permitted. Nothing was requested."""


class _Root:
    """Adapter with the one method the existing access check needs."""
    def __init__(self, root):
        self.root = Path(root)

    def path(self, *parts):
        return self.root.joinpath(*parts)


def registration_hash(doc: dict) -> str:
    body = {k: v for k, v in doc.items() if k not in ('registration_hash', 'frozen_utc')}
    return hashlib.sha256(json.dumps(body, sort_keys=True, default=str).encode()).hexdigest()


def registration_state(root, registration_file) -> dict:
    path = Path(root) / registration_file
    try:
        doc = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError):
        return {'frozen': False, 'reason': 'registration file missing or unreadable'}
    if doc.get('status') != 'FROZEN':
        return {'frozen': False, 'reason': f"registration status is {doc.get('status')!r}, not FROZEN", 'hash_if_frozen_now': registration_hash(doc)}
    if registration_hash(doc) != doc.get('registration_hash'):
        return {'frozen': False, 'reason': 'registration_hash does not match the body'}
    try:
        frozen = datetime.fromisoformat(str(doc['frozen_utc']).replace('Z', '+00:00'))
        if frozen.tzinfo is None or frozen > datetime.now(timezone.utc):
            raise ValueError
    except (KeyError, ValueError):
        return {'frozen': False, 'reason': 'frozen_utc missing, naive or in the future'}
    return {'frozen': True, 'hash': doc['registration_hash'], 'frozen_utc': frozen.isoformat(), 'settings_science_sha256': (doc.get('universe') or {}).get('settings_science_sha256')}


def refusal_path(state_dir) -> Path:
    return Path(state_dir) / 'refused.json'


def record_refusal(state_dir, detail: str, when: float):
    p = refusal_path(state_dir)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({'refused_utc': datetime.fromtimestamp(when, timezone.utc).isoformat(), 'detail': detail,
                             'action': 'collection stopped; remove this file only after the provider has said access is allowed'}, indent=1) + '\n')


def require_open(root, settings) -> dict:
    """Raise CollectionRefused unless every lock is open. Returns the evidence summary."""
    latch = refusal_path(settings['_state_dir'])
    if latch.exists():
        raise CollectionRefused(f'a previous provider refusal is on record ({latch}); not retrying')
    try:
        digest = require_diagnostic_access(_Root(root))
    except DiagnosticAccessUnverified as exc:
        raise CollectionRefused(str(exc)) from exc
    reg = registration_state(root, settings['registration_file'])
    if not reg['frozen']:
        raise CollectionRefused('prospective registration is not frozen: ' + reg['reason'])
    from appl.prospective.settings import science_hash
    if reg['settings_science_sha256'] != science_hash(settings):
        raise CollectionRefused('config/prospective.yaml (universe, strategies, portfolios or observation protocol) differs from the frozen registration; amend, do not edit')
    return {'permission_record_sha256': digest, 'registration_hash': reg['hash'], 'registration_frozen_utc': reg['frozen_utc']}
