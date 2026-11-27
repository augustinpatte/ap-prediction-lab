"""Visible progress for long foreground downloads.

A long run must never be silent. The meter prints one line at most every `every_s` seconds with
elapsed time, request count, megabytes downloaded, disk used against the storage budget and, when
the caller knows the total, an estimated time remaining.
"""
from __future__ import annotations

import time

from .storage import dir_size_bytes


def fmt_seconds(s: float) -> str:
    s = int(max(s, 0))
    return f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}" if s >= 3600 else f"{s // 60:02d}:{s % 60:02d}"


class ProgressMeter:
    def __init__(self, say, client, data_dir, budget_gb: float, every_s: float = 5.0, clock=time.monotonic):
        self.say, self.client, self.data_dir, self.budget_gb = say, client, data_dir, budget_gb
        self.every_s, self.clock = every_s, clock
        self.t0 = self.clock()
        self._last = float("-inf")

    def elapsed(self) -> float:
        return self.clock() - self.t0

    def line(self, label: str, done: int | None = None, total: int | None = None) -> str:
        used = dir_size_bytes(self.data_dir)
        parts = [f"[{fmt_seconds(self.elapsed())}]", label]
        if done is not None and total:
            parts.append(f"{done}/{total}")
            if done > 0 and self.elapsed() > 0:
                parts.append(f"eta {fmt_seconds(self.elapsed() / done * (total - done))}")
        st = self.client.stats()
        parts.append(f"| {st['requests']} requests, {st['retries']} retries, "
                     f"{st['bytes_downloaded'] / 1e6:.1f} MB downloaded")
        parts.append(f"| disk {used / 1e6:.1f} MB ({100 * used / (self.budget_gb * 1e9):.2f}% of {self.budget_gb:g} GB)")
        return " ".join(parts)

    def tick(self, label: str, done: int | None = None, total: int | None = None, force: bool = False) -> None:
        now = self.clock()
        if force or now - self._last >= self.every_s:
            self._last = now
            self.say(self.line(label, done, total))
