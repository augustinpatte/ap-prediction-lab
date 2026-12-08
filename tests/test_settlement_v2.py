"""Protocol V2 settlement: identity, the restricted contract read and the evidence rule. Offline fixtures only; the actual-chain
sample is recorded in reports/vike_replay_readiness/actual_chain_verification_results.json."""
from __future__ import annotations

import json

import httpx
import pytest

from appl.ingestion import rpc
from appl.multi_strategy import settlement_v2 as v2

WORD = lambda x: f'{x:064x}'
# topic0 of the NegRiskModule log in transaction 0x296358100d60e208ebc10defbfda814ca7f0780788fb1f448e445972f96c975c
TOPIC_ON_CHAIN = '0xe560c1a2847d4cf2e66de11fe592605556989449f38cc3ab96e2e287daa68caa'


def cid_of(module=2, base=0xabc, arity=11, index=3):
    if module == 1:
        arity = index = 0
    return f'0x{(module << 248) | (base << 120) | (arity << 104) | (index << 8):064x}'


def tokens_of(cid):
    return [str(int(cid, 16)), str(int(cid, 16) | 1)]


class Chain:
    """A stand-in endpoint: `results` is condition word -> [yes, no]; absent means unresolved."""

    def __init__(self, results=None, *, derived=(), paid=None, modules=None, latest=1000, ts=1_800_000_000):
        self.results, self.derived, self.paid = {int(k, 16): v for k, v in (results or {}).items()}, {int(k, 16) for k in derived}, paid
        self.modules = modules or {1: rpc.BINARY_MODULE, 2: rpc.NEGRISK_MODULE}
        self.latest, self.ts, self.reads, self.blocks = latest, ts, [], []

    def call(self, method, params=None):
        if method == 'eth_blockNumber':
            return hex(self.latest)
        if method == 'eth_getBlockByNumber':
            return {'timestamp': hex(self.ts)}
        raise AssertionError(method)

    def contract_read(self, contract, signature, args, block):
        assert (contract, signature) in rpc.CONTRACT_READS
        self.reads.append(signature)
        self.blocks.append(block)
        if signature == 'moduleById(uint256)':
            return '0x' + WORD(int(self.modules[args[0]], 16))
        if signature == 'getResult(bytes31)':
            r = self.results.get(args[0])
            return '0x' + WORD(32) + (WORD(0) if r is None else WORD(2) + WORD(r[0]) + WORD(r[1]))
        if signature == 'getPayout(uint256,uint256)':
            cid, outcome = args[0] & ~0xff, args[0] & 0xff
            if cid not in self.results:
                raise rpc.RpcReverted('unresolved')
            value = (self.paid or self.results[cid])[outcome]
            return '0x' + WORD(value)
        if signature == 'result(bytes31,uint256)':
            if args[0] in self.derived or args[0] not in self.results:
                raise rpc.RpcReverted('out of bounds')
            return '0x' + WORD(self.results[args[0]][args[1]])
        raise AssertionError(signature)

    def close(self):
        pass


# --- identity ----------------------------------------------------------------------------------------------------------------
def test_identity_reads_the_published_bit_layout():
    cid = cid_of(2, arity=11, index=3)
    got = v2.identity(cid, tokens_of(cid))
    assert (got['module'], got['arity'], got['condition_index'], got['structure']) == (2, 11, 3, 'v2_negrisk')
    assert int(got['event_id'], 16) == int(cid, 16) - (3 << 8)
    assert v2.identity(cid_of(1), tokens_of(cid_of(1)))['structure'] == 'v2_binary'


@pytest.mark.parametrize('bad', [
    cid_of(3),                                        # combinatorial: unsupported
    cid_of(2, arity=1, index=0),                      # neg-risk needs at least two conditions
    cid_of(2, arity=3, index=4),                      # beyond the synthetic Other
    f'0x{int(cid_of(2), 16) | 1 << 50:064x}',         # reserved bits set
    f'0x{int(cid_of(2), 16) | 1 << 24:064x}',         # another resolution chain
    '0x' + 'c' * 64,
])
def test_identity_refuses_everything_else(bad):
    assert v2.identity(bad, tokens_of(bad)) is None


def test_outcome_order_is_part_of_the_identity():
    cid = cid_of()
    assert v2.identity(cid, tokens_of(cid)[::-1]) is None
    assert v2.identity(cid, tokens_of(cid_of(index=4))) is None


# --- the evidence rule ----------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize('module,result,payouts', [
    (2, [1_000_000, 0], (1.0, 0.0)), (2, [0, 1_000_000], (0.0, 1.0)),
    (1, [500_000, 500_000], (0.5, 0.5)), (1, [250_000, 750_000], (0.25, 0.75)),
])
def test_verified_payouts_including_fractional_binary(module, result, payouts):
    cid = cid_of(module)
    chain = Chain({cid: result})
    got = v2.Verifier(chain).verify(cid, tokens_of(cid))
    assert got['status'] == 'verified'
    assert tuple(got['token_payouts'][t] for t in tokens_of(cid)) == payouts
    assert got['checked_block'] == 1000 - 127 and set(chain.blocks) == {1000 - 127}          # 128 confirmations
    assert got['historical_available_at'] == chain.ts


@pytest.mark.parametrize('chain,status', [
    (Chain({}), 'pending'),                                                          # unresolved or disputed
    (Chain({cid_of(): [1_000_000, 0]}, paid=[0, 1_000_000]), 'pending'),             # PositionManager disagrees
    (Chain({cid_of(): [500_000, 500_000]}), 'pending'),                              # a neg-risk result must be one-hot
    (Chain({cid_of(): [1, 1]}), 'pending'),                                          # does not sum to one
    (Chain({cid_of(): [1_000_000, 0]}, modules={2: '0x' + '9' * 40}), 'unsupported'),
])
def test_anything_inconclusive_does_not_settle(chain, status):
    got = v2.Verifier(chain).verify(cid_of(), tokens_of(cid_of()))
    assert got['status'] == status and 'token_payouts' not in got


def test_a_derived_sibling_result_verifies_and_is_distinguishable():
    cid = cid_of()
    chain = Chain({cid: [0, 1_000_000]}, derived=[cid])
    verifier = v2.Verifier(chain)
    assert verifier.verify(cid, tokens_of(cid))['status'] == 'verified'
    assert verifier.stored_directly(v2.identity(cid, tokens_of(cid))) is False


def test_condition_resolved_log_decoding():
    cid = cid_of()
    log = {'address': rpc.NEGRISK_MODULE, 'topics': [v2.RESOLVED_TOPIC, cid], 'removed': False,
           'data': '0x' + WORD(32) + WORD(2) + WORD(1_000_000) + WORD(0)}
    assert v2.decode_condition_resolved(log, cid, rpc.NEGRISK_MODULE) == [1_000_000, 0]
    for broken in ({'removed': True}, {'address': rpc.BINARY_MODULE}, {'topics': [v2.RESOLVED_TOPIC, cid_of(index=1)]}, {'data': '0x00'}):
        with pytest.raises(ValueError):
            v2.decode_condition_resolved(log | broken, cid, rpc.NEGRISK_MODULE)


# --- the transport stays read-only --------------------------------------------------------------------------------------------
def client(handler):
    return rpc.RpcClient('https://rpc.example.org/v1/TOKEN123', requests_per_second=1000, transport=httpx.MockTransport(handler))


def test_contract_read_sends_only_a_view_call_with_no_sender_or_value():
    sent = []
    c = client(lambda r: sent.append(json.loads(r.content)) or httpx.Response(200, json={'result': '0x' + WORD(1)}))
    cid = int(cid_of(), 16)
    c.contract_read(rpc.NEGRISK_MODULE, 'getResult(bytes31)', [cid], 500)
    body = sent[0]
    assert body['method'] == 'eth_call' and set(body['params'][0]) == {'to', 'data'} and body['params'][1] == '0x1f4'
    assert body['params'][0]['data'] == '0x' + rpc.keccak256(b'getResult(bytes31)')[:4].hex() + WORD(cid)


def test_the_resolution_topic_is_the_one_seen_on_chain_on_2026_12_08():
    assert v2.RESOLVED_TOPIC == TOPIC_ON_CHAIN


@pytest.mark.parametrize('contract,signature,args,block', [
    (rpc.POSITION_MANAGER, 'setApprovalForAll(address,bool)', [1, 1], 5),
    (rpc.POSITION_MANAGER, 'safeTransferFrom(address,address,uint256,uint256,bytes)', [1, 2, 3, 4, 5], 5),
    (rpc.NEGRISK_MODULE, 'redeem(address,uint256,uint256)', [1, 2, 3], 5),
    (rpc.NEGRISK_MODULE, 'reportResult(bytes31,uint256[])', [1, 2], 5),
    ('0x' + '1' * 40, 'getResult(bytes31)', [int(cid_of(), 16)], 5),               # right function, wrong contract
    (rpc.BINARY_MODULE, 'getResult(bytes31)', [int(cid_of(2), 16)], 5),            # a neg-risk id on the binary module
    (rpc.NEGRISK_MODULE, 'getResult(bytes31)', [int(cid_of(), 16) | 1], 5),        # not a canonical condition id
    (rpc.POSITION_MANAGER, 'getPayout(uint256,uint256)', [1, 2], 5),               # only the nominal amount
    (rpc.POSITION_MANAGER, 'moduleById(uint256)', [3], 5),
    (rpc.POSITION_MANAGER, 'moduleById(uint256)', [1], 'latest'),
])
def test_every_other_contract_read_is_refused_before_any_io(contract, signature, args, block):
    calls = []
    c = client(lambda r: calls.append(r) or httpx.Response(200, json={'result': '0x'}))
    with pytest.raises(rpc.ForbiddenMethod):
        c.contract_read(contract, signature, args, block)
    assert not calls


def test_eth_call_is_still_not_a_callable_method():
    c = client(lambda r: pytest.fail('no request expected'))
    with pytest.raises(rpc.ForbiddenMethod):
        c.call('eth_call', [{'to': rpc.POSITION_MANAGER, 'data': '0x'}, 'latest'])


@pytest.mark.parametrize('status', [200, 400])
def test_a_contract_revert_is_told_apart_from_a_node_failure(status):
    cid = int(cid_of(), 16)
    c = client(lambda r: httpx.Response(status, json={'error': {'code': 3, 'message': 'execution reverted'}}))
    with pytest.raises(rpc.RpcReverted):
        c.contract_read(rpc.NEGRISK_MODULE, 'getResult(bytes31)', [cid], 5)
    c = client(lambda r: httpx.Response(200, json={'error': {'code': -32000, 'message': 'missing trie node'}}))
    with pytest.raises(RuntimeError) as error:
        c.contract_read(rpc.NEGRISK_MODULE, 'getResult(bytes31)', [cid], 5)
    assert not isinstance(error.value, rpc.RpcReverted) and 'TOKEN123' not in str(error.value)
