"""Append-only, hash-chained decision ledger. Editing or deleting any past line breaks the chain.
This makes tampering detectable; it does not make it impossible (the owner can rewrite the file).
For stronger evidence, publish the latest hash somewhere you cannot edit."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

GENESIS = "0" * 64


class LedgerCorrupt(RuntimeError):
    pass


def _digest(prev: str, body: dict) -> str:
    return hashlib.sha256((prev + json.dumps(body, sort_keys=True, separators=(",", ":"))).encode()).hexdigest()


class Ledger:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        entries = self.verify()
        self.head = entries[-1]["hash"] if entries else GENESIS
        self.n = len(entries)

    def verify(self) -> list[dict]:
        if not self.path.exists():
            return []
        entries, prev = [], GENESIS
        for i, line in enumerate(self.path.read_text().splitlines()):
            e = json.loads(line)
            if e["prev"] != prev or e["hash"] != _digest(prev, e["body"]) or e["body"]["seq"] != i:
                raise LedgerCorrupt(f"ledger chain broken at line {i + 1}")
            prev = e["hash"]
            entries.append(e)
        return entries

    def append(self, kind: str, data: dict) -> str:
        body = {"seq": self.n, "kind": kind, **data}
        h = _digest(self.head, body)
        with self.path.open("a") as f:
            f.write(json.dumps({"prev": self.head, "hash": h, "body": body}) + "\n")
        self.head, self.n = h, self.n + 1
        return h
