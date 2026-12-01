"""The December 2 command (`run`): quota exhaustion, safe stop, resume from the checkpoint, frozen journals, dashboard refresh. SYNTHETIC."""
import importlib.util
import json
import sys
from argparse import Namespace
from pathlib import Path

import pytest

from appl.multi_strategy import pipeline as P
from appl.multi_strategy import runner
from appl.multi_strategy.quota import QuotaState

from test_ms_driver import FakeRpc, world  # noqa: F401  (fixture)

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts' / 'multi_strategy_pilot.py'


def load_script():
    spec = importlib.util.spec_from_file_location('ms_pilot_script', SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def lookup_rows(world_root):
    return (P.ARCHIVE / '_market_lookup.jsonl').read_text()


def exhaust(remaining=0):
    QuotaState(P.STATE / 'quota_state.json').observe({'x-vike-quota-limit': '400', 'x-vike-quota-remaining': str(remaining), 'x-vike-quota-reset': '2099-01-01'}, 'test')


def test_run_stops_safely_on_quota_exhaustion_and_resumes_from_the_checkpoint(world, capsys):
    root, client = world
    rows = lookup_rows(root)
    (P.ARCHIVE / '_market_lookup.jsonl').write_text('')                    # nothing looked up yet; the provider quota is spent
    exhaust(0)
    mod = load_script()
    mod.cmd_run(Namespace(max_requests=None))
    out = capsys.readouterr().out
    assert 'STOPPED SAFELY' in out and 'resumes from the checkpoint' in out
    assert client.paths == []                                              # not one request while the quota is exhausted
    assert not (P.STATE / 'journal_record.json').exists() and not (P.OUT / 'candidate_manifest.json').exists()    # nothing replayed, no outcome read
    page = (P.OUT / 'dashboard.html').read_text()                         # the dashboard stays useful while incomplete
    assert 'Metadata acquisition' in page and 'INCOMPLETE' in page
    # after the reset the lookup checkpoint is complete (a later run fetched it); the SAME command continues to the end
    (P.ARCHIVE / '_market_lookup.jsonl').write_text(rows)
    exhaust(300)
    mod.cmd_run(Namespace(max_requests=None))
    assert (P.STATE / 'journal_record.json').exists() and (P.OUT / 'portfolio_ledgers.json').exists() and (P.OUT / 'portfolio_comparison.json').exists()
    first = (P.STATE / 'journal_record.json').read_text()
    n = len(client.paths)
    mod.cmd_run(Namespace(max_requests=None))                              # a third launch changes nothing frozen and requests nothing new
    assert (P.STATE / 'journal_record.json').read_text() == first and len(client.paths) == n
    ledgers = json.loads((P.OUT / 'portfolio_ledgers.json').read_text())
    assert set(ledgers['portfolios']['EM1']) >= {runner.REFERENCE_ARM, runner.TARGET_ARM}


def test_run_after_an_interrupted_settlement_continues_and_reuses_cached_proofs(world, capsys):
    root, client = world
    mod = load_script()
    mod.cmd_run(Namespace(max_requests=1))                                 # settlement is interrupted after one provider request
    first_hints = len(client.paths)
    assert first_hints == 1
    mod.cmd_run(Namespace(max_requests=None))                              # resumes: the cached condition is not requested again
    cache = [json.loads(l) for l in (P.STATE / 'proof_cache.jsonl').read_text().splitlines()]
    keys = [c['key'] for c in cache if c['status'] == 'verified']
    assert len(keys) == len(set(keys)) == len(client.paths)                # one provider request and one proof per condition, for every portfolio
    led = json.loads((P.OUT / 'portfolio_ledgers.json').read_text())
    assert led['portfolios']['CAL70-24H'][runner.TARGET_ARM]['pending_positions'] == 0


def test_dashboard_command_makes_no_provider_or_chain_request(world, capsys):
    root, client = world
    mod = load_script()
    mod.cmd_run(Namespace(max_requests=None))
    before = (len(client.paths), FakeRpc.requests_made)
    mod.cmd_dashboard(Namespace())
    assert (len(client.paths), FakeRpc.requests_made) == before
    assert (P.OUT / 'dashboard.html').exists()


def test_replay_refuses_to_run_without_the_registered_amendment(world):
    root, _ = world
    (root / 'config/amendment_multi_strategy_A1_target50.yaml').unlink()
    with pytest.raises(SystemExit, match='not registered'):
        P.stage_replay()
    with pytest.raises(SystemExit, match='not registered'):
        P.stage_verify()


def test_ledger_refuses_to_run_if_a_frozen_journal_changed(world):
    root, _ = world
    P.stage_manifest(); P.stage_replay(); P.stage_settle()
    from appl.em1_paper.engine import Engine
    e = Engine(P.STATE / runner.db_name('CAL70-24H', 'first_row_in_window'), None, arms=runner.arms_for('CAL70-24H', 'first_row_in_window'), research_mode=True)
    with e.db:
        e.db.execute("DELETE FROM decisions WHERE rowid IN (SELECT rowid FROM decisions LIMIT 1)")
    e.close()
    with pytest.raises(SystemExit, match='changed since it was frozen'):
        P.stage_ledger()
