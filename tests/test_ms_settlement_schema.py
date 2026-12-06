"""Regression tests for the provider settlement response (SYNTHETIC values, documented field names).

Bug fixed 2026-12-06: the parser looked for block_number/block/blockNumber. The provider sends `resolved_block`, so two
resolved positions were recorded as pending with 'no block hint' and would never have been retried."""
import json

import pytest

from appl.em1_paper.settlement import USDC_E, binary_position_id
from appl.multi_strategy import settlement as S
from test_ms_settlement import CID, TOKENS, FakeRpc, engine

TS = 1_700_000_500


def row(**over):
    base = {'condition_id': CID, 'market_known': True, 'outcomes': ['Yes', 'No'], 'payouts': [1, 0], 'question': 'synthetic?', 'resolved_block': 100,
            'resolved_ts_ms': TS * 1000, 'slug': 'synthetic', 'token_ids': TOKENS, 'winning_index': 0, 'winning_outcome': 'Yes', 'winning_token_id': TOKENS[0]}
    base.update(over)
    return {k: v for k, v in base.items() if v is not ...}


def run(tmp_path, hint, rpc=None, **kw):
    e = engine(tmp_path, 'a.db')
    cache = S.ProofCache(tmp_path / 'p.jsonl')
    calls = []
    rep = S.settle_conditions([CID], {CID: TOKENS}, cache, [e], vike_get=lambda p: (calls.append(p) or hint), rpc=rpc or FakeRpc(block_ts=TS),
                              latest_block=1000, permit=lambda r: (True, ''), **kw)
    settled = e.db.execute('SELECT settled FROM positions').fetchone()[0]
    e.close()
    return rep, cache, calls, settled


def test_documented_resolved_block_response_is_verified_and_settles(tmp_path):
    rep, cache, _, settled = run(tmp_path, [row()])
    assert rep['verified'] == 1 and rep['applied'] == 1 and settled == 1
    rec = cache.get(CID, TOKENS)
    assert rec['block_number'] == 100 and rec['resolved_at'] == TS and rec['parser_version'] == S.PARSER_VERSION


def test_empty_response_and_unrecognised_schema_are_told_apart(tmp_path):
    assert S.parse_hint([], CID, TOKENS)['kind'] == 'no_resolution'
    for bad in ([row(resolved_block=...)], [{'block_number': 100}], {'resolved_block': 100}, [row(resolved_block='100')], [row(resolved_block=True)],
                [row(resolved_ts_ms=...)], [row(resolved_ts_ms=TS)], ['x']):
        got = S.parse_hint(bad, CID, TOKENS)
        assert got['kind'] == 'unrecognised_schema', bad
        assert 'unrecognised response schema' in got['reason']
    rep, cache, _, settled = run(tmp_path, [row(resolved_block=...)])
    assert settled == 0 and cache.get(CID, TOKENS)['hint']['kind'] == 'unrecognised_schema' and cache.get(CID, TOKENS)['retry']
    assert cache.get(CID, TOKENS)['hint']['response']                      # the raw answer is kept for diagnosis


@pytest.mark.parametrize('over', [{'condition_id': '0x' + '33' * 32}, {'token_ids': ['1', '2']}])
def test_identity_mismatch_is_invalid(over):
    assert S.parse_hint([row(**over)], CID, TOKENS)['kind'] == 'invalid'


def test_two_rows_are_invalid():
    assert S.parse_hint([row(), row()], CID, TOKENS)['kind'] == 'invalid'


@pytest.mark.parametrize('over,why', [({'payouts': [0, 1]}, 'payout conflicts'), ({'resolved_ts_ms': (TS + 60) * 1000}, 'time differs'),
                                      ({'resolved_block': 101}, 'not in the reported resolved_block')])
def test_provider_claims_that_disagree_with_the_chain_keep_the_position_pending(tmp_path, over, why):
    rep, _, _, settled = run(tmp_path, [row(**over)])
    assert settled == 0 and why in rep['pending'][CID]


def test_provider_payout_alone_never_settles(tmp_path):
    rep, _, _, settled = run(tmp_path, [row()], rpc=FakeRpc(logs=[], block_ts=TS))
    assert settled == 0 and rep['verified'] == 0


def legacy_record():
    return {'key': S.proof_key(CID, TOKENS), 'condition_id': CID, 'status': 'pending', 'reason': 'no block hint from the provider response',
            'retry': True, 'fetched_at': 1.0, 'hint': {'raw_block': None}}


def test_a_record_of_the_old_parser_is_retried_once_and_history_is_append_only(tmp_path):
    S.ProofCache(tmp_path / 'p.jsonl').store(legacy_record())
    first = (tmp_path / 'p.jsonl').read_text()
    rep, cache, calls, settled = run(tmp_path, [row()], retry_pending=True)
    assert len(calls) == 1 and settled == 1 and cache.get(CID, TOKENS)['attempts'] == 1
    assert (tmp_path / 'p.jsonl').read_text().startswith(first)
    assert len((tmp_path / 'p.jsonl').read_text().splitlines()) == 2


def test_without_the_retry_switch_nothing_is_requested_again(tmp_path):
    S.ProofCache(tmp_path / 'p.jsonl').store(legacy_record())
    rep, _, calls, settled = run(tmp_path, [row()])
    assert calls == [] and settled == 0 and rep['cached_hits'] == 1


def test_unresolved_condition_is_retried_after_a_cooldown_and_only_a_bounded_number_of_times(tmp_path):
    e = engine(tmp_path, 'a.db')
    cache, calls, now = S.ProofCache(tmp_path / 'p.jsonl'), [], 1_800_000_000.
    def go(t):
        S.settle_conditions([CID], {CID: TOKENS}, cache, [e], vike_get=lambda p: (calls.append(p) or []), rpc=FakeRpc(), latest_block=1000,
                            permit=lambda r: (True, ''), retry_pending=True, now=t)
    go(now); go(now + 60)
    assert len(calls) == 1
    for i in range(1, 12):
        go(now + i * (S.RETRY_COOLDOWN + 1))
    assert len(calls) == S.MAX_ATTEMPTS
    assert e.db.execute('SELECT settled FROM positions').fetchone()[0] == 0
    e.close()


def test_a_response_already_paid_for_is_reused_without_a_request_even_with_no_quota(tmp_path):
    e = engine(tmp_path, 'a.db')
    rep = S.settle_conditions([CID], {CID: TOKENS}, S.ProofCache(tmp_path / 'p.jsonl'), [e], vike_get=lambda p: pytest.fail('request made'),
                              rpc=FakeRpc(block_ts=TS), latest_block=1000, permit=lambda r: (False, 'quota exhausted'), stored_hints={CID: [row()]})
    assert rep['verified'] == 1 and rep['reused_responses'] == 1 and rep['stopped'] is None
    e.close()


def test_a_chain_refusal_stops_the_stage_once(tmp_path):
    class Refusing:
        def call(self, method, params=None):
            raise RuntimeError('HTTP 429')
    rep, _, _, settled = run(tmp_path, [row()], rpc=Refusing())
    assert settled == 0 and 'chain read failed' in rep['stopped']
