"""Append-only journal. Each line names the hash of the line before, so a changed or removed record is detected. A half-written
last line (power cut, kill) is set aside on opening; anything else that does not fit stops the run."""
from __future__ import annotations

import fcntl
import hashlib
import json
import os
from pathlib import Path


class Corrupted(RuntimeError):
    pass


def _sha(line: bytes) -> str:
    return hashlib.sha256(line).hexdigest()


class Journal:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = self.path.with_suffix('.lock').open('a')
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)      # one writer: two would open the same position twice
        except OSError:
            self.lock.close()
            raise Corrupted(f'{self.path.name} is held by another process') from None
        try:
            self.records, self.head = self._load()
        except Exception:
            self.lock.close()
            raise
        self.handle = self.path.open('ab')

    def _load(self):
        if not self.path.exists():
            return [], None
        data = self.path.read_bytes()
        records, head, good = [], None, 0
        for line in data.splitlines(keepends=True):
            try:
                if not line.endswith(b'\n'):
                    raise ValueError('unterminated')
                record = json.loads(line)
            except ValueError:
                if good + len(line) != len(data):
                    raise Corrupted(f'{self.path.name}: unreadable record before the end') from None
                self.path.with_suffix('.torn').write_bytes(line)
                with self.path.open('r+b') as f:
                    f.truncate(good)
                break
            if record.get('prev') != head:
                raise Corrupted(f'{self.path.name}: a record was changed or removed')
            head, good = _sha(line), good + len(line)
            records.append(record)
        return records, head

    def append(self, record: dict, *, durable: bool = False) -> dict:
        record = record | {'prev': self.head}
        line = (json.dumps(record, sort_keys=True, separators=(',', ':'), allow_nan=False) + '\n').encode()
        self.handle.write(line)
        self.handle.flush()
        if durable:                                  # decisions and fills reach the disk before anything else happens
            os.fsync(self.handle.fileno())
        self.head = _sha(line)
        self.records.append(record)
        return record

    def close(self) -> None:
        if not self.handle.closed:
            os.fsync(self.handle.fileno())
            self.handle.close()
        self.lock.close()
