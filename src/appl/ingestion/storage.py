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
