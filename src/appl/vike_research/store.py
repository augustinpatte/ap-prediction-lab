"""Write-once files of the daily replay: universe snapshots and one journal per instant, each journal naming the one before.

Nothing here is rewritten. Accounts are not stored: they are recomputed from the journals and the settlement proofs, so an
interrupted run can leave no half-updated balance behind.
"""
from __future__ import annotations

import contextlib
import fcntl
import hashlib
import json
import os
from pathlib import Path


class Corrupted(RuntimeError):
    """A frozen file differs from what a later journal recorded about it."""


class Busy(RuntimeError):
    pass


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_once(path: Path, value) -> str:
    """Atomically create `path`; FileExistsError if it already exists. Returns the content hash."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f'.{path.name}.{os.getpid()}.tmp')
    with tmp.open('w') as f:
        f.write(json.dumps(value, indent=1, sort_keys=True, allow_nan=False))
        f.flush()
        os.fsync(f.fileno())
    try:
        os.link(tmp, path)            # unlike rename, a link never replaces an existing file
    finally:
        tmp.unlink()
    return sha(path)


@contextlib.contextmanager
def lock(directory: Path):
    """One run at a time."""
    directory.mkdir(parents=True, exist_ok=True)
    with (directory / 'lock').open('w') as f:
        try:
            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise Busy('another replay is running') from None
        yield


def journals(directory: Path) -> list[dict]:
    """Every instant journal in time order, after checking the chain and the universe each one used."""
    out, previous = [], None
    for path in sorted((directory / 'instants').glob('*.json'), key=lambda p: int(p.stem)):
        record = json.loads(path.read_text())
        if record['previous_sha256'] != previous:
            raise Corrupted(f'{path.name}: the journal before it was changed or removed')
        used = record.get('universe_sha256')
        universe = directory / f'universe_{record["instant"]}.json'
        if used is not None and (not universe.exists() or sha(universe) != used):
            raise Corrupted(f'{universe.name}: differs from the snapshot that was replayed')
        previous = sha(path)
        out.append(record)
    return out


def append_journal(directory: Path, record: dict) -> str:
    earlier = sorted((directory / 'instants').glob('*.json'), key=lambda p: int(p.stem))
    if earlier and int(earlier[-1].stem) >= record['instant']:
        raise Corrupted('instants are journaled in time order only')
    return write_once(directory / 'instants' / f'{record["instant"]}.json', record | {'previous_sha256': sha(earlier[-1]) if earlier else None})
