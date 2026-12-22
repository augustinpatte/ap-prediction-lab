"""Every gate that must be open before this scanner may ask a provider for anything. All are closed as delivered.

  1. enabled: true in config/continuous_scanner.yaml
  2. the registration has status FROZEN
  3. owner records in data/continuous/approvals/: provider_access, cost, data_quality, registration (the last one pins the
     SHA-256 of the frozen registration, so a later edit closes the gate again)
  4. the protected-identity registry is present
  5. no refusal latch

The records are written by the owner or on the owner's explicit instruction, never by the scanner.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import yaml

RECORDS = ('provider_access', 'cost', 'data_quality', 'registration')


class Closed(RuntimeError):
    pass


def closed_gates(config: Path, registration: Path, state: Path, identity_registry: Path) -> list[str]:
    why = []
    cfg = yaml.safe_load(config.read_text()) if config.exists() else {}
    if cfg.get('enabled') is not True:
        why.append('config: enabled is not true')
    reg = yaml.safe_load(registration.read_text()) if registration.exists() else {}
    if reg.get('status') != 'FROZEN':
        why.append('registration: not FROZEN')
    for name in RECORDS:
        path = state / 'approvals' / f'{name}.json'
        try:
            record = json.loads(path.read_text())
            ok = record.get('approved_by') == 'owner' and bool(record.get('date'))
        except (OSError, ValueError, AttributeError):
            record, ok = None, False
        if not ok:
            why.append(f'approval record missing or incomplete: {name}')
        elif name == 'registration' and (not registration.exists()
                                         or record.get('sha256') != hashlib.sha256(registration.read_bytes()).hexdigest()):
            why.append('registration: differs from the approved file')
    if not identity_registry.exists():
        why.append('protected-identity registry is missing')
    if (state / 'refused.json').exists():
        why.append('a provider refusal is on record')
    return why


def require(config: Path, registration: Path, state: Path, identity_registry: Path) -> None:
    why = closed_gates(config, registration, state, identity_registry)
    if why:
        raise Closed('; '.join(why))
