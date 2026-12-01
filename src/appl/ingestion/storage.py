"""Storage budget enforcement and checkpoints."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path


class BudgetExceeded(RuntimeError):
    pass


def dir_size_bytes(path: Path) -> int:
    total = 0
    if not path.exists():
        return 0
    for base, _dirs, files in os.walk(path):
        for f in files:
            try:
                total += os.lstat(os.path.join(base, f)).st_size
            except FileNotFoundError:
                pass
    return total


def check_budget(data_dir: Path, max_gb: float, extra_bytes: int = 0) -> int:
    used = dir_size_bytes(data_dir)
    if used + extra_bytes > max_gb * 1e9:
        raise BudgetExceeded(
            f"data directory would use {(used + extra_bytes) / 1e9:.2f} GB, budget is {max_gb} GB"
        )
    return used


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_json_atomic(path: Path, obj) -> None:
    """Write to a temporary file, then rename, so an interruption never leaves a half-written file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(obj, sort_keys=True))
    tmp.replace(path)


class DownloadLedger:
    """Cumulative bytes downloaded across ALL runs. The 5 GB download budget is a project budget,
    not a per-process one, so every run appends what it actually transferred, even if it was interrupted."""

    def __init__(self, path: Path):
        self.path = path
        self.entries: list[dict] = json.loads(path.read_text())["entries"] if path.exists() else []

    def total(self) -> int:
        return sum(e["bytes"] for e in self.entries)

    def add(self, label: str, nbytes: int, note: str = "") -> None:
        import fcntl
        import time
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(self.path.suffix + '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.path.exists():
                self.entries = json.loads(self.path.read_text())["entries"]
            self.entries.append({"unix": int(time.time()), "label": label, "bytes": int(nbytes), "note": note})
            write_json_atomic(self.path, {"entries": self.entries})

    def day_total(self, now: float | None = None) -> int:
        """Bytes recorded since 00:00 UTC of the current day (reservations count in full until reconciled)."""
        import time
        now = time.time() if now is None else now
        start = int(now) - int(now) % 86400
        entries = json.loads(self.path.read_text())["entries"] if self.path.exists() else []
        return sum(e["bytes"] for e in entries if e.get("unix", 0) >= start)

    def reserve(self, label: str, nbytes: int, max_gb: float, daily_cap_bytes: int | None = None) -> str:
        """Atomically reserve bytes; a crash leaves the full reservation counted.

        A daily cap is enforced under the same file lock as the cumulative budget, so concurrent
        processes cannot together exceed either. The cumulative total is never reduced by deletion.
        """
        import fcntl, time, uuid
        if nbytes <= 0:
            raise ValueError('reservation must be positive')
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.with_suffix(self.path.suffix + '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            entries = json.loads(self.path.read_text())['entries'] if self.path.exists() else []
            if sum(e['bytes'] for e in entries)+nbytes > int(max_gb*1e9):
                raise BudgetExceeded('download budget reservation unavailable')
            if daily_cap_bytes is not None:
                start = int(time.time()) - int(time.time()) % 86400
                if sum(e['bytes'] for e in entries if e.get('unix', 0) >= start) + nbytes > daily_cap_bytes:
                    raise BudgetExceeded('daily download cap reservation unavailable')
            ident=uuid.uuid4().hex
            entries.append({'unix':int(time.time()),'label':label,'bytes':int(nbytes),
                            'reservation_id':ident,'note':'conservative in-flight reservation'})
            write_json_atomic(self.path,{'entries':entries})
            self.entries=entries
        return ident

    def finalize_reservation(self, ident: str, actual_bytes: int) -> None:
        """Append unused-byte release once; the original reservation is retained."""
        import fcntl, time
        if actual_bytes < 0:
            raise ValueError('actual bytes must be nonnegative')
        with self.path.with_suffix(self.path.suffix + '.lock').open('a') as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            entries=json.loads(self.path.read_text())['entries']
            matches=[e for e in entries if e.get('reservation_id')==ident and 'finalizes' not in e]
            if len(matches)!=1:
                raise ValueError('unknown or duplicate reservation')
            if any(e.get('finalizes')==ident for e in entries):
                return
            entries.append({'unix':int(time.time()),'label':'reservation reconciliation',
                            'bytes':int(actual_bytes)-matches[0]['bytes'],'finalizes':ident,
                            'note':'actual decoded response bytes less reserved bytes'})
            write_json_atomic(self.path,{'entries':entries})
            self.entries=entries

    def remaining(self, max_gb: float) -> int:
        if self.path.exists():
            self.entries = json.loads(self.path.read_text())["entries"]
        return int(max_gb * 1e9) - self.total()


class Checkpoint:
    """Small JSON checkpoint with atomic writes, so interrupted work can resume."""

    def __init__(self, path: Path):
        self.path = path
        self.data: dict = json.loads(path.read_text()) if path.exists() else {}

    def done(self, key: str) -> bool:
        return key in self.data

    def mark(self, key: str, value=True) -> None:
        self.data[key] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.data, sort_keys=True))
        tmp.replace(self.path)
