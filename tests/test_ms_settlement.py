"""Shared settlement-proof cache, idempotent per-position settlement, historical timing, quota handling (SYNTHETIC)."""
import json

import pytest

from appl.em1_paper.engine import Engine
from appl.em1_paper.settlement import CTF, TOPIC, USDC_E, binary_position_id
from appl.multi_strategy import settlement as S
from appl.multi_strategy.quota import QuotaState, parse_reset
from vike_doc import response

CID = '0x' + '11' * 32
TOKENS = [binary_position_id(CID, i, USDC_E) for i in (1, 2)]


def res_log(a=1, b=0, block=100, cid=CID, index=0):
    words = [2, 64, 2, a, b]
    return {'address': CTF, 'topics': [TOPIC, cid, '0x' + '00' * 32, '0x' + '22' * 32],
            'data': '0x' + ''.join(x.to_bytes(32, 'big').hex() for x in words), 'blockNumber': hex(block), 'removed': False,
            'transactionHash': '0xabc', 'logIndex': hex(index)}


class FakeRpc:
    def __init__(self, logs=None, block_ts=1_700_000_500):
        self.logs, self.calls, self.block_ts = logs if logs is not None else [res_log()], [], block_ts

    def call(self, method, params=None):
        self.calls.append(method)
        if method == 'eth_getLogs':
            return self.logs
        if method == 'eth_getTransactionReceipt':
            return {'status': '0x1', 'logs': self.logs}
        if method == 'eth_getBlockByNumber':
            return {'timestamp': hex(self.block_ts)}
        raise AssertionError(method)


def engine(tmp_path, name, arm='S1-P0-T600', token=TOKENS[0], cost=6.0, shares=10., opened=1_700_000_000.):
    e = Engine(tmp_path / name, None, arms=(arm,), research_mode=True)
    pos = {'shares': shares, 'total_acquisition_cost': cost, 'token_id': token, 'opened_at': opened, 'acquisition_notional': cost, 'fees': 0.}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', ('p1', arm, CID, 'ev', json.dumps(pos)))
        e.db.execute('UPDATE cash SET amount=amount-? WHERE arm=?', (cost, arm))
    return e


def vike_ok(calls, ts=1_700_000_500):
    def get(path):
        calls.append(path)
        return response(path.rsplit('/', 1)[1], 100, ts)
    return get


def test_one_proof_is_fetched_once_and_applied_to_every_engine(tmp_path):
    e1, e2 = engine(tmp_path, 'a.db'), engine(tmp_path, 'b.db', token=TOKENS[1])
    cache, rpc, vcalls = S.ProofCache(tmp_path / 'proofs.jsonl'), FakeRpc(), []
    rep = S.settle_conditions([CID], {CID: TOKENS}, cache, [e1, e2], vike_get=vike_ok(vcalls), rpc=rpc, latest_block=1000, permit=lambda r: (True, ''))
    assert rep['verified'] == 1 and rep['applied'] == 2 and rep['rejected'] == 0
    assert len(vcalls) == 1 and rpc.calls.count('eth_getLogs') == 1          # evidence acquired once
    s1 = json.loads(e1.db.execute('SELECT payload FROM settlements').fetchone()[0])
    s2 = json.loads(e2.db.execute('SELECT payload FROM settlements').fetchone()[0])
    assert s1['payout'] == 10.0 and s2['payout'] == 0.0                        # separate accounting, same proof
    assert s1['proof_sha256'] == s2['proof_sha256']
    e1.close(); e2.close()


def test_second_run_uses_the_cache_and_cannot_settle_twice(tmp_path):
    e = engine(tmp_path, 'a.db')
    cache, rpc, vcalls = S.ProofCache(tmp_path / 'p.jsonl'), FakeRpc(), []
    S.settle_conditions([CID], {CID: TOKENS}, cache, [e], vike_get=vike_ok(vcalls), rpc=rpc, latest_block=1000, permit=lambda r: (True, ''))
    cash = e.db.execute("SELECT amount FROM cash").fetchone()[0]
    cache2 = S.ProofCache(tmp_path / 'p.jsonl')                                # fresh process
    rep = S.settle_conditions([CID], {CID: TOKENS}, cache2, [e], vike_get=vike_ok(vcalls), rpc=rpc, latest_block=1000, permit=lambda r: (True, ''))
    assert rep['cached_hits'] == 1 and rep['fetched'] == 0 and rep['applied'] == 0
    assert len(vcalls) == 1
    assert e.db.execute("SELECT amount FROM cash").fetchone()[0] == cash
    assert e.db.execute('SELECT count(*) FROM settlements').fetchone()[0] == 1
    e.close()


def test_historical_availability_is_the_block_time_not_the_verification_time(tmp_path):
    e = engine(tmp_path, 'a.db')
    S.settle_conditions([CID], {CID: TOKENS}, S.ProofCache(tmp_path / 'p.jsonl'), [e], vike_get=vike_ok([]), rpc=FakeRpc(block_ts=1_700_000_500),
                        latest_block=1000, permit=lambda r: (True, ''))
    s = json.loads(e.db.execute('SELECT payload FROM settlements').fetchone()[0])
    assert s['historical_available_at'] == 1_700_000_500
    assert s['verified_at'] > 1_700_000_500 and s['verified_at'] != s['historical_available_at']
    e.close()


def test_scheduled_end_is_never_used_as_availability(tmp_path):
    rec = S.fetch_record(CID, TOKENS, vike_get=vike_ok([], 1_700_000_777), rpc=FakeRpc(block_ts=1_700_000_777), latest_block=1000)
    assert rec['historical_available_at'] == 1_700_000_777
    src = open(S.__file__).read()
    assert "'end'" not in src and 'end_date' not in src


def test_missing_hint_stays_pending_and_is_recorded(tmp_path):
    e = engine(tmp_path, 'a.db')
    cache = S.ProofCache(tmp_path / 'p.jsonl')
    rep = S.settle_conditions([CID], {CID: TOKENS}, cache, [e], vike_get=lambda p: [], rpc=FakeRpc(), latest_block=1000, permit=lambda r: (True, ''))
    assert CID in rep['pending'] and rep['verified'] == 0
    assert e.db.execute('SELECT settled FROM positions').fetchone()[0] == 0
    assert cache.get(CID, TOKENS)['status'] == 'pending'
    e.close()


def test_negative_risk_token_mapping_is_never_settled_by_guess(tmp_path):
    odd = ['111', '222']                                                       # not the derived binary USDC.e ids
    e = engine(tmp_path, 'a.db', token='111')
    rep = S.settle_conditions([CID], {CID: odd}, S.ProofCache(tmp_path / 'p.jsonl'), [e], vike_get=vike_ok([]), rpc=FakeRpc(), latest_block=1000,
                              permit=lambda r: (True, ''))
    assert rep['verified'] == 0 and 'token mapping' in rep['pending'][CID]
    assert e.db.execute('SELECT settled FROM positions').fetchone()[0] == 0
    e.close()


def test_insufficient_confirmations_keep_the_position_pending(tmp_path):
    e = engine(tmp_path, 'a.db')
    rep = S.settle_conditions([CID], {CID: TOKENS}, S.ProofCache(tmp_path / 'p.jsonl'), [e], vike_get=vike_ok([]), rpc=FakeRpc(), latest_block=150,
                              permit=lambda r: (True, ''))
    assert rep['verified'] == 0 and 'confirmations' in rep['pending'][CID]
    e.close()


# --- quota -------------------------------------------------------------------------------------------------------------
def test_quota_exhaustion_stops_before_any_request_and_preserves_pending(tmp_path):
    e = engine(tmp_path, 'a.db')
    calls = []
    rep = S.settle_conditions([CID], {CID: TOKENS}, S.ProofCache(tmp_path / 'p.jsonl'), [e], vike_get=vike_ok(calls), rpc=FakeRpc(), latest_block=1000,
                              permit=lambda r: (False, 'quota exhausted'))
    assert rep['stopped'] == 'quota exhausted' and calls == []
    assert e.db.execute('SELECT settled FROM positions').fetchone()[0] == 0
    e.close()


def test_interrupted_lookup_resumes_without_repeating_requests(tmp_path):
    cache = S.ProofCache(tmp_path / 'p.jsonl')
    cids = ['0x' + f'{i:02x}' * 32 for i in range(1, 4)]
    toks = {c: [binary_position_id(c, i, USDC_E) for i in (1, 2)] for c in cids}
    seen = []

    def get(path):
        seen.append(path)
        if len(seen) == 2:
            raise S.Stop('quota reserve reached')
        return response(path.rsplit('/', 1)[1], 100, 1_700_000_500)
    logs = {c: [res_log(cid=c)] for c in cids}

    class R(FakeRpc):
        def call(self, method, params=None):
            if method == 'eth_getLogs':
                return logs[params[0]['topics'][1]]
            return super().call(method, params)
    rep1 = S.settle_conditions(cids, toks, cache, [], vike_get=get, rpc=R(), latest_block=1000, permit=lambda r: (True, ''))
    assert rep1['stopped'] and rep1['fetched'] == 1
    seen.clear()
    rep2 = S.settle_conditions(cids, toks, S.ProofCache(tmp_path / 'p.jsonl'), [], vike_get=lambda p: (seen.append(p) or response(p.rsplit('/', 1)[1], 100, 1_700_000_500)), rpc=R(),
                               latest_block=1000, permit=lambda r: (True, ''))
    assert rep2['cached_hits'] == 1 and rep2['fetched'] == 2 and len(seen) == 2    # the first condition was not requested again


def test_torn_cache_line_is_ignored(tmp_path):
    p = tmp_path / 'p.jsonl'
    rec = S.fetch_record(CID, TOKENS, vike_get=vike_ok([]), rpc=FakeRpc(), latest_block=1000)
    p.write_text(json.dumps(rec) + '\n{"key": "x", "sta')
    assert S.ProofCache(p).get(CID, TOKENS)['status'] == 'verified'


def test_quota_state_blocks_until_the_provider_reset_and_never_guesses(tmp_path):
    clock = [1_700_000_000.0]
    q = QuotaState(tmp_path / 'q.json', clock=lambda: clock[0])
    assert q.permit(25)[0]                                                    # no observation yet: one request allowed
    q.observe({'x-vike-quota-limit': '400', 'x-vike-quota-remaining': '0', 'x-vike-quota-reset': str(clock[0] + 3600)}, 'test')
    ok, why = q.permit(25)
    assert not ok and 'reset in 1.00 h' in why
    clock[0] += 3601
    assert q.permit(25)[0]
    q2 = QuotaState(tmp_path / 'q2.json', clock=lambda: clock[0])
    q2.observe({'x-vike-quota-remaining': '3', 'x-vike-quota-reset': 'tomorrow-ish'}, 'test')
    ok, why = q2.permit(25)
    assert not ok and 'could not be parsed' in why


def test_reset_header_formats_are_parsed_as_utc_without_local_timezone():
    assert parse_reset('2026-12-02') == (1796169600.0, 'date_only_assumed_utc_midnight')       # the header the provider actually sends
    assert parse_reset('2026-12-02T00:00:00Z') == (1796169600.0, 'iso8601')
    assert parse_reset('2026-12-02T00:00:00') == (1796169600.0, 'iso8601')
    assert parse_reset('1796169600') == (1796169600.0, 'epoch_s')
    assert parse_reset('1796169600000') == (1796169600.0, 'epoch_ms')
    assert parse_reset(None)[0] is None


def test_a_refusal_after_the_stated_reset_blocks_for_an_hour_not_a_loop(tmp_path):
    clock = [1796169600.0 + 60]
    q = QuotaState(tmp_path / 'q.json', clock=lambda: clock[0])
    q.observe({'x-vike-quota-limit': '400', 'x-vike-quota-remaining': '0', 'x-vike-quota-reset': '2026-12-02'}, 'test')
    ok, why = q.permit(25)
    assert not ok and 'reset in 1.00 h' in why
    clock[0] += 3601
    assert q.permit(25)[0]
