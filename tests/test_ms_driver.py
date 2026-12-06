"""Orchestration glue of the driver, end to end, on a SYNTHETIC archive with fake network clients and a temporary project root.
Proves stage order, frozen journals, outcome access only after the freeze, shared settlement, comparison and report generation.
Nothing here is evidence."""
import contextlib
import json
import shutil
from pathlib import Path

import polars as pl
import pytest

from appl.em1_paper.settlement import CTF, TOPIC, USDC_E, binary_position_id
from appl.multi_strategy import pipeline as P
from appl.multi_strategy import amendment, registration, reporting, runner
from vike_doc import response

REAL = Path(__file__).resolve().parents[1]
DAY0 = 1_700_000_000
END = DAY0 + 90_000


def cid(i):
    return '0x' + f'{i:02x}' * 32


def toks(i):
    return [binary_position_id(cid(i), k, USDC_E) for k in (1, 2)]


class FakeClient:
    last_quota = {'x-vike-quota-limit': '400', 'x-vike-quota-remaining': '300', 'x-vike-quota-reset': '2099-01-01'}

    def __init__(self):
        self.paths = []

    def get_json(self, url):
        self.paths.append(url)
        return response(url.rsplit('/', 1)[1], 100, DAY0 + 200_000)


class FakeRpc:
    requests_made = 0

    def __init__(self, *a, **k):
        pass

    def call(self, method, params=None):
        FakeRpc.requests_made += 1
        if method == 'eth_blockNumber':
            return hex(10_000)
        if method == 'eth_getLogs':
            c = params[0]['topics'][1]
            return [self.log(c)]
        if method == 'eth_getTransactionReceipt':
            c = '0x' + params[0][2:10] * 8
            return {'status': '0x1', 'logs': [self.log(c)]}
        if method == 'eth_getBlockByNumber':
            return {'timestamp': hex(DAY0 + 200_000)}
        raise AssertionError(method)

    @staticmethod
    def log(c):
        words = [2, 64, 2, 0, 1]                                  # second outcome wins everywhere
        return {'address': CTF, 'topics': [TOPIC, c, '0x' + '00' * 32, '0x' + '22' * 32],
                'data': '0x' + ''.join(x.to_bytes(32, 'big').hex() for x in words), 'blockNumber': hex(100), 'removed': False,
                'transactionHash': '0x' + c[2:10] + 'ff' * 28, 'logIndex': '0x0'}

    def close(self):
        pass


@pytest.fixture()
def world(tmp_path, monkeypatch):
    root = tmp_path / 'root'
    for rel in (registration.PREREG_FILE, registration.FROZEN_FILE, 'config/preregistration_em1_economic.yaml', 'experiments/manifests/frozen_v3_candidates.json',
                'reports/multi_strategy_economic/historical_lead_reconstruction.json'):
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(REAL / rel, root / rel)
    (root / 'experiments/results').mkdir(parents=True)
    amendment.write(root)                       # amendment A1 (TARGET50) is registered before any journal, as in the real workflow
    arch = root / 'data/archive/vike'
    arch.mkdir(parents=True)
    order = [cid(i) for i in range(1, 5)]
    (arch / '_lookup_order.json').write_text(json.dumps({'order': order}))
    (arch / '_prior_ids.json').write_text(json.dumps({'conditions': [], 'tokens': []}))
    (arch / '_market_lookup.jsonl').write_text('\n'.join(json.dumps({'condition_id': c, 'end_date': END * 1000, 'token_ids': toks(i), 'neg_risk': 0, 'slug': f'fam-{i}-a-b'})
                                                          for i, c in enumerate(order, 1)) + '\n')
    rows = []
    for i in range(1, 5):
        for t, (bid, ask) in zip(toks(i), ((.295, .305), (.695, .705))):
            rows += [{'token_id': t, 'condition_id': cid(i), 'ts': s * 1000 - 20, 'local_ts': s * 1000, 'bid': bid, 'ask': ask, 'bid_size': 500., 'ask_size': 500.,
                      'category': 'politics'} for s in range(DAY0, END, 20)]
    frame = pl.DataFrame(rows)
    monkeypatch.setattr(P, 'ROOT', root)
    monkeypatch.setattr(P, 'ARCHIVE', arch)
    monkeypatch.setattr(P, 'STATE', root / 'data/multi_strategy')
    monkeypatch.setattr(P, 'OUT', root / 'reports/multi_strategy_economic')
    monkeypatch.setattr(P, 'archive_frame', lambda doc=None: (frame, {'politics': 'a' * 64, 'tech': 'b' * 64}))
    client = FakeClient()

    @contextlib.contextmanager
    def accounted(cfg, label, reserve, requests_per_second=1.0):
        yield client
    monkeypatch.setattr(P.vike, 'accounted_client', accounted)
    monkeypatch.setattr('appl.ingestion.rpc.RpcClient', FakeRpc)
    return root, client


def test_driver_stages_end_to_end(world):
    root, client = world
    assert P.stage_verify()['status'] == 'FROZEN'
    assert P.stage_lookup()['remaining'] == 0                                   # complete checkpoint: no request at all
    assert client.paths == []
    man = P.stage_manifest()
    assert man['conditions'] == 4 and 'candidate_manifest_sha256' in man
    rep = P.stage_replay()
    assert rep['status'].startswith('journals frozen')
    record = json.loads((P.STATE / 'journal_record.json').read_text())
    for key in ('registration_hash', 'dataset_hash', 'candidate_manifest_sha256', 'frozen_parameters_sha256', 'model_hashes', 'combined_journal_sha256', 'journals'):
        assert key in record
    assert record['outcomes_read_before_this_record'] is False and record['model_hashes']['strategy_config_hashes']
    assert any(v['decision_journal_sha256'] != v['execution_journal_sha256'] for v in record['journals'].values())
    assert 'proof_cache.jsonl' not in {p.name for p in P.STATE.iterdir()}       # no outcome evidence existed before the freeze
    again = P.stage_replay()                                                   # resume: reproduces, never overwrites
    assert 'already frozen' in again['status']
    st = P.stage_settle()
    assert st['verified'] >= 1 and st['stopped'] is None and st['rpc_requests'] >= 1
    n_hint_requests = len(client.paths)
    assert n_hint_requests == st['verified']                                    # one provider request per condition, however many portfolios hold it
    led = P.stage_ledger()                                                      # accounting replay: reads the proof cache only
    assert led['strategies'] and len(client.paths) == n_hint_requests
    ledgers = json.loads((P.OUT / 'portfolio_ledgers.json').read_text())
    for sid, d in ledgers['portfolios'].items():
        assert d[runner.TARGET_ARM]['initial_capital'] == 1000. and d[runner.REFERENCE_ARM]['initial_capital'] == 1000.
        assert d[runner.TARGET_ARM]['accounting_identity_ok'] and d[runner.REFERENCE_ARM]['accounting_identity_ok']
    cal_t = ledgers['portfolios']['CAL70-24H'][runner.TARGET_ARM]
    assert cal_t['acquisitions'] == 4 and cal_t['settled_positions'] == 4 and cal_t['committed_acquisition_cost'] == 0
    res = P.stage_compare()
    assert res['strategies']
    registry = (root / 'experiments/results/registry.jsonl').read_text().strip().splitlines()
    assert json.loads(registry[-1])['run'] == 'multi_strategy_economic_1'
    port = json.loads((P.OUT / 'portfolio_comparison.json').read_text())['portfolio_comparison']
    cal = port['CAL70-24H']['first_row_in_window'][runner.PRIMARY_ARM]
    assert cal['acquisitions'] >= 1 and cal['settled_positions'] == cal['acquisitions'] and cal['net_realized_pnl'] is not None
    # second settle: everything is cached, no new provider request
    st2 = P.stage_settle()
    assert st2['fetched'] == 0 and len(client.paths) == n_hint_requests
    out = reporting.generate(root)
    assert 'dashboard.html' in out['written']
    page = (P.OUT / 'dashboard.html').read_text()
    assert 'CAL70-24H' in page and 'TARGET50' in page and 'RECORDED' in page and 'SYNTHETIC-FIXTURE' not in page


def test_replay_refuses_a_manifest_built_under_another_registration(world):
    root, _ = world
    P.stage_manifest()
    m = P.OUT / 'candidate_manifest.json'
    d = json.loads(m.read_text())
    d['registration_hash'] = '0' * 64
    m.write_text(json.dumps(d))
    with pytest.raises(SystemExit, match='different registration'):
        P.stage_replay()


def test_manifest_waits_for_the_outcome_blind_lookup_to_complete(world):
    root, _ = world
    (P.ARCHIVE / '_market_lookup.jsonl').write_text('')
    res = P.stage_manifest()
    assert res['stopped'] and res['remaining'] == 4 and not (P.OUT / 'candidate_manifest.json').exists()


def test_compare_refuses_to_read_outcomes_if_a_journal_was_altered(world):
    root, _ = world
    P.stage_manifest(); P.stage_replay()
    from appl.em1_paper.engine import Engine
    e = Engine(P.STATE / runner.db_name('EM1', 'first_row_in_window'), None, arms=runner.arms_for('EM1', 'first_row_in_window'), research_mode=True)
    with e.db:
        e.db.execute("DELETE FROM decisions WHERE rowid IN (SELECT rowid FROM decisions LIMIT 1)")
    e.close()
    with pytest.raises(SystemExit, match='changed since it was frozen'):
        P.stage_settle()


def test_lookup_stops_before_any_request_while_the_provider_quota_is_exhausted(world):
    root, client = world
    (P.ARCHIVE / '_market_lookup.jsonl').write_text('')
    from appl.multi_strategy.quota import QuotaState
    import time
    QuotaState(P.STATE / 'quota_state.json').observe({'x-vike-quota-limit': '400', 'x-vike-quota-remaining': '0', 'x-vike-quota-reset': '2099-01-01'}, 'test')
    res = P.stage_lookup()
    assert res['requests_made'] == 0 and 'reset in' in res['stopped'] and client.paths == []


def test_lookup_progress_is_case_insensitive_so_no_condition_is_requested_twice(world):
    root, client = world
    rows = [json.loads(l) for l in (P.ARCHIVE / '_market_lookup.jsonl').read_text().splitlines()]
    rows[0]['condition_id'] = rows[0]['condition_id'].upper().replace('0X', '0x')       # a provider may echo a different letter case
    (P.ARCHIVE / '_market_lookup.jsonl').write_text('\n'.join(json.dumps(r) for r in rows) + '\n')
    assert P.lookup_status()['remaining'] == 0
    assert P.stage_lookup()['remaining'] == 0 and client.paths == []
