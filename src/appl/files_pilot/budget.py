"""The storage and download estimate that must pass BEFORE any download. All ceilings are checked together; any one refuses."""
from __future__ import annotations

import json
import shutil
import time
from datetime import datetime, timezone
from pathlib import Path

from ..ingestion.storage import dir_size_bytes


class OverBudget(RuntimeError):
    pass


def entries(ledger: Path) -> list[dict]:
    return json.loads(ledger.read_text())['entries'] if ledger.exists() else []


def totals(ledgers: list[Path], own: Path, now: float) -> dict:
    """Bytes recorded by every worktree's download ledger: all time, this UTC day, and by this pilot."""
    today = datetime.fromtimestamp(now, timezone.utc).date().isoformat()
    every = [e for path in ledgers for e in entries(path)]
    return {'cumulative': sum(e['bytes'] for e in every),
            'today': sum(e['bytes'] for e in every if datetime.fromtimestamp(e['unix'], timezone.utc).date().isoformat() == today),
            'session': sum(e['bytes'] for e in entries(own))}


def check(planned: int, limits: dict, used: dict, active_storage: int, free_disk: int) -> dict:
    """Pure. `limits` holds the ceilings in bytes; returns the figures it judged or raises OverBudget naming every ceiling passed."""
    after = {'session': used['session'] + planned, 'today': used['today'] + planned, 'cumulative': used['cumulative'] + planned,
             'active_storage': active_storage + planned, 'free_disk': free_disk - planned}
    over = [f'{name} would be {after[name] / 1e9:.2f} GB (ceiling {limits[name] / 1e9:.2f})'
            for name in ('session', 'today', 'cumulative', 'active_storage') if after[name] > limits[name]]
    if after['free_disk'] < limits['min_free_disk']:
        over.append(f'free disk would be {after["free_disk"] / 1e9:.2f} GB (floor {limits["min_free_disk"] / 1e9:.2f})')
    if over:
        raise OverBudget('; '.join(over))
    return {'planned_bytes': planned} | {f'{k}_after': v for k, v in after.items()}


class Budget:
    def __init__(self, registration: dict, roots: list[Path], own_ledger: Path, profile_record: Path, disk_at: Path):
        record = json.loads(profile_record.read_text())          # the owner's activated research profile, read only
        if not record.get('explicit_confirmation'):
            raise OverBudget('the research resource profile is not activated')
        b = registration['budgets']
        self.limits = {'session': int(b['session_download_bytes']), 'today': 5_000_000_000,
                       'cumulative': int(record['max_download_gb'] * 1e9),
                       'active_storage': min(int(record['max_storage_gb'] * 1e9), int(b['active_storage_bytes'])),
                       'min_free_disk': int(b['min_free_disk_bytes'])}
        self.roots, self.own, self.disk_at = roots, own_ledger, disk_at

    def permit(self, planned: int, now: float | None = None) -> dict:
        ledgers = [r / 'data/download_ledger.json' for r in self.roots]
        storage = sum(dir_size_bytes(r / 'data') for r in self.roots)
        return check(int(planned), self.limits, totals(ledgers, self.own, now or time.time()), storage,
                     shutil.disk_usage(self.disk_at).free)
