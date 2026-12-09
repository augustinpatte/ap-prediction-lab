"""The active-storage ceiling, enforced in every day of the replay (amendment REPLAY-1-A17).

The active research profile (`data/resource_profile.json`, 10 GB since 2026-12-05) caps the size of the project's `data/` folder. The
daily command used to be bound only by the download budget, which does not see what stays on disk. Now:

  * the first request of a run measures `data/` once; every request after it adds the size of what it wrote; the folder is measured
    again every RESCAN_EVERY requests and whenever the added bytes pass RESCAN_BYTES, so other writers cannot hide;
  * a request is refused, as a `Stop`, if the folder plus the largest answer one request can bring would pass the ceiling;
  * a run that starts within WARN_FRACTION of the ceiling says so, in the status report.

Nothing here deletes anything. Frozen decisions can be reproduced only from the universe snapshots, the instant journals, the settlement
proofs, the request log and the cached answers their rows were built from, so those are PROTECTED: when the ceiling is reached, collection
stops and the owner decides what to free. What could be reclaimed without touching them is only listed (`reclaimable`): half-written
`*.part` files and the temporary files of write-once writers.
"""
from __future__ import annotations

import os
from pathlib import Path

from ..config import Config
from ..ingestion.storage import dir_size_bytes
from . import ROOT, STATE
from .client import Stop

HARD_CEILING_BYTES = 10_000_000_000  # registered maximum (research profile, owner record 2026-12-05); a lower profile still binds
MAX_ANSWER_BYTES = 64_000_000        # the largest decoded answer the HTTP client accepts (ingestion.vike.accounted_client)
RESCAN_EVERY, RESCAN_BYTES = 50, 200_000_000
WARN_FRACTION = 0.8
PROTECTED = ('replay/universe_*.json', 'replay/instants/*.json', 'replay/proofs.jsonl', 'requests.jsonl', 'windows.jsonl', 'cache/*',
             'sealed_outcomes.jsonl', 'decisions.parquet', 'weather/*')


def ceiling_bytes(cfg: Config | None = None) -> int:
    """The active profile's storage ceiling, never above 10 GB. Without an activated record the original 5 GB profile applies."""
    return min(int((cfg or Config(ROOT)).budgets.max_storage_gb * 1e9), HARD_CEILING_BYTES)


class Guard:
    def __init__(self, data_dir: Path, ceiling: int, margin: int = MAX_ANSWER_BYTES):
        self.data_dir, self.ceiling, self.margin = Path(data_dir), int(ceiling), int(margin)
        self.base: int | None = None
        self.added = self.checks = 0

    def used(self) -> int:
        if self.base is None or self.checks % RESCAN_EVERY == 0 or self.added > RESCAN_BYTES:
            self.base, self.added = dir_size_bytes(self.data_dir), 0
        return self.base + self.added

    def permit(self, extra: int | None = None) -> None:
        """Stop unless `extra` more bytes (the margin by default) still fit under the ceiling."""
        extra = self.margin if extra is None else extra
        used = self.used()
        self.checks += 1
        if used + extra > self.ceiling:
            raise Stop(f'active storage ceiling: {used / 1e9:.2f} GB used of {self.ceiling / 1e9:.1f} GB, '
                       f'{extra / 1e6:.0f} MB needed; nothing more is requested and nothing is deleted')

    def wrote(self, nbytes: int) -> None:
        self.added += max(0, int(nbytes))

    def report(self) -> dict:
        used = self.used()
        return {'used_gb': round(used / 1e9, 3), 'ceiling_gb': round(self.ceiling / 1e9, 1), 'fraction': round(used / self.ceiling, 3),
                'warning': used >= WARN_FRACTION * self.ceiling, 'at_ceiling': used + self.margin > self.ceiling}


_guard: Guard | None = None


def real() -> Guard:
    """The one guard of the real project folder, built from the active profile."""
    global _guard
    if _guard is None:
        cfg = Config(ROOT)
        _guard = Guard(cfg.path('data'), ceiling_bytes(cfg))
    return _guard


def reclaimable(state: Path = STATE) -> list[Path]:
    """Files that no frozen decision needs: interrupted half-writes only. Listed, never removed here."""
    out = [p for p in state.rglob('*.part') if p.is_file()]
    out += [p for p in state.rglob('.*.tmp') if p.is_file()]
    return sorted(out)


def protected_bytes(state: Path = STATE) -> int:
    """Size of what a frozen decision may need: never offered for removal."""
    seen: set = set()
    for pattern in PROTECTED:
        seen |= {p for p in state.glob(pattern) if p.is_file() and p not in set(reclaimable(state))}
    return sum(os.lstat(p).st_size for p in seen)


def snapshot(guard: Guard | None = None, state: Path = STATE) -> dict:
    g = guard or (real() if state == STATE else Guard(state, ceiling_bytes()))
    return g.report() | {'protected_mb': round(protected_bytes(state) / 1e6, 1), 'reclaimable_files': len(reclaimable(state)),
                         'deleted_by_the_replay': 0}
