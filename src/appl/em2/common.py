"""Paths and small helpers shared by the EM2-MF stages. No network anywhere in this package."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
OUT = ROOT / 'reports/em2'                 # committed: aggregates only
STATE = ROOT / 'data/em2'                  # gitignored: per-market rows, engine databases, quote grids
EXP2 = ROOT / 'data/multi_strategy2'
SPORTS = ('sports', 'esports')


def jdump(path, obj):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=1, sort_keys=True, default=_default, allow_nan=False) + '\n')


def _default(x):
    if hasattr(x, 'item'):
        return x.item()
    if hasattr(x, 'tolist'):
        return x.tolist()
    return str(x)


def clean(obj):
    """NaN and infinities become None, recursively, so reports are valid JSON."""
    if isinstance(obj, dict):
        return {str(k): clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [clean(v) for v in obj]
    if hasattr(obj, 'item') and not isinstance(obj, (str, bytes)):
        obj = obj.item()
    if isinstance(obj, float) and (obj != obj or obj in (float('inf'), float('-inf'))):
        return None
    return obj


def sha_file(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 22), b''):
            h.update(chunk)
    return h.hexdigest()


def utc(ts) -> str:
    return datetime.fromtimestamp(float(ts), timezone.utc).strftime('%Y-%m-%dT%H:%M:%SZ')


def registry(entry: dict):
    with (ROOT / 'experiments/results/registry.jsonl').open('a') as f:
        f.write(json.dumps({'run': 'em2_mf', 'utc': datetime.now(timezone.utc).isoformat(), **entry}, sort_keys=True, default=_default) + '\n')
