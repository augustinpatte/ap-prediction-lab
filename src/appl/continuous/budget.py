"""Bounded consumption: requests (minute, UTC day, calendar month), downloaded bytes, stored bytes, and the refusal latch.

A request is counted BEFORE it is sent, so a crash can only over-count. A refusal closes the door until the owner removes the
latch file. Nothing is ever deleted to make room.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

from ..ingestion.storage import dir_size_bytes

REFUSALS = (401, 403, 429, 451)


class Stop(RuntimeError):
    pass


def _utc(now_ms: int) -> datetime:
    return datetime.fromtimestamp(now_ms / 1000, timezone.utc)


class Budget:
    def __init__(self, directory: Path, limits: dict, counted_roots: tuple = ()):
        self.directory = Path(directory)
        self.limits = limits
        self.log = self.directory / 'requests.jsonl'
        self.latch = self.directory / 'refused.json'
        self.roots = (self.directory,) + tuple(Path(p) for p in counted_roots)
        self.day, self.month, self.bytes_day = Counter(), Counter(), Counter()
        self.minute: list = []
        self._stored = None
        self._since_scan = 0
        for line in self.log.read_text().splitlines() if self.log.exists() else []:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            self._count(e['t'], e.get('requests', 0), e.get('bytes', 0))

    def _count(self, now_ms: int, requests: int, size: int) -> None:
        d = _utc(now_ms)
        self.day[d.date().isoformat()] += requests
        self.month[d.strftime('%Y-%m')] += requests
        self.bytes_day[d.date().isoformat()] += size

    def _write(self, record: dict) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with self.log.open('a') as f:
            f.write(json.dumps(record, sort_keys=True) + '\n')

    def stored_bytes(self) -> int:
        if self._stored is None or self._since_scan > 50:
            self._stored, self._since_scan = sum(dir_size_bytes(p) for p in self.roots), 0
        return self._stored

    def permit(self, now_ms: int, expected_bytes: int = 0) -> None:
        if self.latch.exists():
            raise Stop('a provider refusal is on record; nothing more is requested')
        d, lim = _utc(now_ms), self.limits
        self.minute = [t for t in self.minute if now_ms - t < 60_000]
        if len(self.minute) >= lim['requests_per_minute']:
            raise Stop('per-minute request limit')
        if self.day[d.date().isoformat()] >= lim['requests_per_day']:
            raise Stop('daily request limit')
        if self.month[d.strftime('%Y-%m')] >= lim['requests_per_month']:
            raise Stop('monthly request limit')
        if self.bytes_day[d.date().isoformat()] + expected_bytes > lim['download_bytes_per_day']:
            raise Stop('daily download limit')
        if self.stored_bytes() + expected_bytes > lim['storage_bytes']:
            raise Stop('storage ceiling; nothing is deleted')

    def spend(self, now_ms: int, expected_bytes: int = 0) -> None:
        self.permit(now_ms, expected_bytes)
        self.minute.append(now_ms)
        self._count(now_ms, 1, 0)
        self._write({'t': now_ms, 'requests': 1})

    def received(self, now_ms: int, size: int) -> None:
        self._count(now_ms, 0, size)
        self._since_scan += 1
        self._write({'t': now_ms, 'requests': 0, 'bytes': size})

    def answer(self, now_ms: int, status: int) -> None:
        if status in REFUSALS:
            self.directory.mkdir(parents=True, exist_ok=True)
            self.latch.write_text(json.dumps({'t': now_ms, 'status': status}) + '\n')
            raise Stop(f'refused ({status})')

    def usage(self, now_ms: int) -> dict:
        d = _utc(now_ms)
        return {'requests_today': self.day[d.date().isoformat()], 'requests_this_month': self.month[d.strftime('%Y-%m')],
                'bytes_today': self.bytes_day[d.date().isoformat()], 'stored_bytes': self.stored_bytes(),
                'refused': self.latch.exists()}
