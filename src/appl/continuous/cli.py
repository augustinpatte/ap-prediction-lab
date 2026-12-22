"""Command line. Foreground, started by hand. Nothing here runs by itself and there is no scheduler.

    status     which gates are closed (all of them, as delivered)
    demo       a short run on synthetic data, written to a temporary folder
    report     the daily report of an existing journal
    compare    the registered comparison of the observation designs, from an existing journal
    run        refused: the live loop is not enabled until the gates open and the activation steps are done
"""
from __future__ import annotations

import json
import tempfile
from pathlib import Path

from ..multi_strategy.holdout_identity import ProtectedRegistry
from . import CONFIG, REGISTRATION, ROOT, STATE, compare, gates, report
from .engine import Engine
from .journal import Journal
from .providers import synthetic

IDENTITY = ROOT / 'data/protected/identity_registry.json'


def demo(directory: Path, markets: int = 40, events: int = 100_000) -> dict:
    start = synthetic.DAY * 21_000 * 1000                              # a fixed artificial date
    infos = [synthetic.market(i, start // 1000 + 86_400 + 60 * (i % 30)) for i in range(markets)]
    journal = Journal(directory / 'journal.jsonl')
    engine = Engine(journal, ProtectedRegistry())
    engine.discover(infos, start)
    for e in synthetic.generate(infos, start, events):
        engine.on_event(e)
    engine.tick(engine.clock + 900_000)
    engine.flush_counters()
    out = report.build(journal.records, engine.proofs, engine.clock)
    journal.close()
    return out


def main(argv) -> int:
    step = argv[0] if argv else 'status'
    if step == 'status':
        why = gates.closed_gates(CONFIG, REGISTRATION, STATE, IDENTITY)
        print('CONTINUOUS-1 is DISABLED:' if why else 'all gates are open')
        print('\n'.join(f'  - {w}' for w in why))
        return 0
    if step == 'demo':
        with tempfile.TemporaryDirectory() as tmp:
            print('SYNTHETIC DATA: a test of the machinery, not a result.')
            print(report.render(demo(Path(tmp))))
        return 0
    if step in ('report', 'compare'):
        journal = Journal(Path(argv[1]) if len(argv) > 1 else STATE / 'journal.jsonl')
        proofs = {r['record']['condition_id']: r['record'] for r in journal.records if r['kind'] == 'proof'}
        now = max((r.get('t', 0) for r in journal.records), default=0)
        print(report.render(report.build(journal.records, proofs, now)) if step == 'report'
              else json.dumps(compare.build(journal.records, proofs, now), indent=1, sort_keys=True))
        journal.close()
        return 0
    if step == 'run':
        why = gates.closed_gates(CONFIG, REGISTRATION, STATE, IDENTITY)
        print('REFUSED, nothing was requested: ' + ('; '.join(why) if why else
              'the live loop is deliberately not implemented before provider freshness is measured (see the activation list)'))
        return 3
    print(json.dumps({'steps': ['status', 'demo', 'report', 'compare', 'run']}))
    return 2
