"""SYNTHETIC fixture for the dashboard. Everything here is invented to exercise the interface; the numbers are never research results.
`build_fixture_root(tmp)` returns a throw-away project root outside the repository results directory."""
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path

from appl.em1_paper.engine import Engine
from appl.multi_strategy import amendment, dashboard_data, ledger, runner
from appl.multi_strategy import settlement as S
from appl.multi_strategy.strategies import FavouriteBenchmark

from test_ms_pipeline import DAY0, cid, cell24, q, table, toks
from test_ms_target50 import TimedRpc, mk, positions, rows_for

REPO = Path(__file__).resolve().parents[1]


def copy_registration(root: Path):
    for rel in ('config/preregistration_multi_strategy.yaml', 'config/preregistration_em1_economic.yaml', 'experiments/manifests/frozen_multi_strategy.json'):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REPO / rel, root / rel)


def build_fixture_root(tmp: Path, *, settle=True, zero_strategy=True) -> Path:
    root = tmp / 'fixture_root'
    copy_registration(root)
    amendment.write(root)
    state = root / 'data/multi_strategy'
    end1, end2 = DAY0 + 90_000, DAY0 + 190_000
    markets = [mk(i, end1) for i in range(1, 11)] + [mk(i, end2) for i in range(11, 15)]
    rows = rows_for(markets)
    strategies = {'CAL70-24H': cell24(), 'B1-FAV-BENCH': FavouriteBenchmark()}
    tbl = table(rows)
    runner.run_all(markets, tbl, strategies, state)
    engines = {sid: Engine(state / runner.db_name(sid, 'first_row_in_window'), None, arms=runner.arms_for(sid, 'first_row_in_window'), research_mode=True) for sid in strategies}
    cache = S.ProofCache(state / 'proof_cache.jsonl')
    tokens = {m['id']: m['tokens'] for m in markets}
    if settle:
        winners = {cid(i): (1 if i in (1, 2, 3, 4, 5, 11, 12) else 0) for i in range(1, 15)}
        available = {i: DAY0 + 95_000 for i in range(1, 11)} | {i: DAY0 + 195_000 for i in range(11, 15)}
        rpc = TimedRpc(winners, available)
        S.settle_conditions([m['id'] for m in markets], tokens, cache, list(engines.values()),
                            vike_get=lambda p: [{'block_number': rpc.block_of[p.rsplit('/', 1)[1]]}], rpc=rpc, latest_block=900_000, permit=lambda r: (True, ''))
    now = DAY0 + 400_000.
    result = {}
    for sid, e in engines.items():
        arms = tuple(r[0] for r in e.db.execute('SELECT arm FROM cash ORDER BY arm'))
        led, info = ledger.build_ledger(state / runner.db_name(sid, 'first_row_in_window'), state / 'ledger' / ledger.ledger_name(sid, 'first_row_in_window'),
                                        markets, tbl, arms, cache, tokens)
        result[sid] = {arm: ledger.ledger_metrics(led, arm, now, policy_label=dashboard_data.portfolio_group(arm, sid)) for arm in arms}
        led.close()
        e.close()
    out = root / dashboard_data.OUT_NAME
    out.mkdir(parents=True, exist_ok=True)
    (out / 'portfolio_ledgers.json').write_text(json.dumps({'registration_hash': 'SYNTHETIC', 'journals_verified_unchanged_utc': 'SYNTHETIC', 'portfolios': result,
                                                            'replay_info': {}}, sort_keys=True, default=str))
    return root


def fixture_data(root: Path) -> dict:
    return dashboard_data.build(root, data_kind='SYNTHETIC-FIXTURE', now=datetime(2000, 1, 1, tzinfo=timezone.utc))
