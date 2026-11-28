"""Foreground EM1 paper orchestration. Diagnostic only; no orders are sent."""
from __future__ import annotations

import json
import time
from pathlib import Path

from appl.em1_paper.engine import ARMS, Engine
from appl.entry_models.em1 import Bundle


def run(cfg, args):
    if args.minutes <= 0 or args.max_markets <= 0 or args.max_mb <= 0:
        raise ValueError('minutes, max-markets and max-mb must be positive')
    path = Path(args.state)
    if path.exists() and not args.resume:
        raise ValueError('state already exists; use --resume')
    if args.resume and not path.exists():
        raise ValueError('cannot resume missing state')
    path.parent.mkdir(parents=True, exist_ok=True)
    manifest = json.loads(cfg.path('experiments', 'manifests', 'frozen_v3_candidates.json').read_text())
    bundle = Bundle.from_state(manifest['body']['entry_model'])
    engine = Engine(path, bundle)
    try:
        print('EM1 diagnostic state opened; discovery adapter pending', flush=True)
        deadline = time.monotonic() + args.minutes * 60
        while time.monotonic() < deadline:
            time.sleep(min(1, max(0, deadline - time.monotonic())))
        result = [engine.report(arm, time.time()) for arm in ARMS]
        print(json.dumps({'status': 'stopped', 'portfolios': result}, sort_keys=True), flush=True)
    finally:
        engine.close()
    return 0
