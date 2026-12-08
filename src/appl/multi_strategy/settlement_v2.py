"""Independent on-chain settlement of Polymarket Protocol V2 positions (PositionManager system). Read-only.

Source: github.com/Polymarket/polymarket-v2-external at 741f8bb (src/libraries/Ids.sol, src/modules/), read 2026-12-08.

  position id = [module 8 | base hash 128 | arity 16 | reserved 64 | resolution chain 16 | condition index 16 | outcome 8]
  condition id = position id with the outcome byte cleared (bytes31; zero-padded to bytes32 in listings and logs)
  outcome 0 = YES (first token), 1 = NO. Module 1 = BinaryModule, 2 = NegRiskModule, 3 = combinatorial (unsupported here).
  A result is [yes, no] in millionths. Binary results may be fractional; neg-risk results are one-hot. NegRiskModule.getResult
  also serves results it never stores: siblings of a YES are NO, and the synthetic "Other" is YES when every real one is NO.

Evidence rule: the module's own answer at a pinned block with at least 128 confirmations, equal to what PositionManager would
pay for both outcomes. An empty answer (unresolved, disputed, not yet reported) is pending. No provider answer is used.

ASSUMPTIONS: the proxies still run the published code (they are upgradeable by Polymarket; the module routing is re-read each
run); the RPC endpoint reports chain state honestly, as for the legacy log proofs.
"""
from __future__ import annotations

from ..ingestion.rpc import (BINARY_MODULE, NEGRISK_MODULE, NOMINAL_AMOUNT, POSITION_MANAGER, RpcReverted, topic0)

CONFIRMATIONS = 128
DENOMINATOR = 1_000_000
MODULES = {1: BINARY_MODULE, 2: NEGRISK_MODULE}
STRUCTURE = {1: 'v2_binary', 2: 'v2_negrisk'}
RESOLVED_TOPIC = topic0('ConditionResolved(bytes31,uint256[])')


def identity(condition_id: str, tokens) -> dict | None:
    """The V2 identity of an ordered (YES, NO) token pair, or None when it is not a supported V2 condition."""
    try:
        cid, (a, b) = int(condition_id, 16), (int(str(t)) for t in tokens)
    except (TypeError, ValueError):
        return None
    module = cid >> 248
    if module not in MODULES or cid & 0xff or a != cid or b != cid | 1:
        return None
    if (cid >> 40) & (2 ** 64 - 1) or (cid >> 24) & 0xffff:          # reserved bits unused today; resolution chain 0 = Polygon
        return None
    arity, index = (cid >> 104) & 0xffff, (cid >> 8) & 0xffff
    if (module == 1 and (arity or index)) or (module == 2 and (arity < 2 or index > arity)):
        return None
    return {'module': module, 'contract': MODULES[module], 'arity': arity, 'condition_index': index, 'structure': STRUCTURE[module],
            'condition_id': f'0x{cid:064x}', 'event_id': f'0x{cid >> 24 << 24:064x}'}


def decode_uint_array(answer: str) -> list:
    """ABI decoding of a returned uint256[]; anything malformed raises."""
    body = answer[2:] if isinstance(answer, str) and answer.startswith('0x') else None
    if body is None or len(body) % 64 or len(body) < 128:
        raise ValueError('malformed array answer')
    words = [int(body[i:i + 64], 16) for i in range(0, len(body), 64)]
    if words[0] != 32 or len(words) != 2 + words[1]:
        raise ValueError('malformed array answer')
    return words[2:]


def pinned_block(rpc) -> tuple[int, int]:
    """(block, timestamp): the newest block that has CONFIRMATIONS confirmations, itself included."""
    number = int(rpc.call('eth_blockNumber'), 16) - CONFIRMATIONS + 1
    block = rpc.call('eth_getBlockByNumber', [hex(number), False])
    if not isinstance(block, dict) or 'timestamp' not in block:
        raise RuntimeError('the pinned block timestamp is unavailable')
    return number, int(block['timestamp'], 16)


class Verifier:
    """One run's verifier: a pinned block, the module routing checked once, one record per condition."""

    def __init__(self, rpc):
        self.rpc = rpc
        self.block, self.block_ts = pinned_block(rpc)
        self._routed: dict = {}

    def routed(self, module: int) -> bool:
        if module not in self._routed:
            answer = self.rpc.contract_read(POSITION_MANAGER, 'moduleById(uint256)', [module], self.block)
            self._routed[module] = len(answer) == 66 and '0x' + answer[-40:].lower() == MODULES[module] and int(answer[:26], 16) == 0
        return self._routed[module]

    def result(self, found: dict) -> list:
        return decode_uint_array(self.rpc.contract_read(found['contract'], 'getResult(bytes31)', [int(found['condition_id'], 16)], self.block))

    def stored_directly(self, found: dict) -> bool:
        """False when getResult derived the answer from sibling outcomes."""
        try:
            self.rpc.contract_read(found['contract'], 'result(bytes31,uint256)', [int(found['condition_id'], 16), 0], self.block)
        except RpcReverted:
            return False
        return True

    def verify(self, condition_id: str, tokens) -> dict:
        """{'status': 'verified' | 'pending' | 'unsupported', ...}. Transport failures raise and leave no record."""
        tokens = [str(t) for t in tokens]
        base = {'key': f'137:v2:{str(condition_id).lower()}:{"/".join(tokens)}', 'chain_id': 137, 'condition_id': str(condition_id).lower(),
                'token_mapping': tokens, 'system': 'v2'}
        found = identity(condition_id, tokens)
        if found is None:
            return base | {'status': 'unsupported', 'reason': 'not a supported Protocol V2 condition'}
        base |= {'contract': found['contract'], 'structure': found['structure'], 'checked_block': self.block, 'checked_block_ts': self.block_ts}
        if not self.routed(found['module']):
            return base | {'status': 'unsupported', 'reason': 'PositionManager routes this module elsewhere than the published address'}
        result = self.result(found)
        if not result:
            return base | {'status': 'pending', 'reason': 'no result on chain (unresolved, disputed or not yet reported)'}
        if len(result) != 2 or sum(result) != DENOMINATOR:
            return base | {'status': 'pending', 'reason': f'unexpected result vector {result}'}
        if found['module'] == 2 and result[0] not in (0, DENOMINATOR):
            return base | {'status': 'pending', 'reason': 'a neg-risk result must be one-hot'}
        for token, numerator in zip(tokens, result):
            try:
                paid = int(self.rpc.contract_read(POSITION_MANAGER, 'getPayout(uint256,uint256)', [int(token), NOMINAL_AMOUNT], self.block), 16)
            except RpcReverted:
                return base | {'status': 'pending', 'reason': 'PositionManager would not pay although the module reports a result'}
            if paid != numerator:
                return base | {'status': 'pending', 'reason': 'PositionManager payout differs from the module result'}
        return base | {'status': 'verified', 'result': result,
                       'token_payouts': {t: n / DENOMINATOR for t, n in zip(tokens, result)},
                       'historical_available_at': self.block_ts,          # an upper bound on the resolution time (REPLAY-1-A7)
                       'evidence_basis': 'module result and PositionManager payout at a block with at least 128 confirmations'}


def decode_condition_resolved(log: dict, condition_id: str, module_contract: str) -> list:
    """The [yes, no] vector of a ConditionResolved log of that module for that condition; anything else raises."""
    topics = log.get('topics') or []
    if (str(log.get('address', '')).lower() != module_contract or len(topics) != 2 or str(topics[0]).lower() != RESOLVED_TOPIC
            or str(topics[1]).lower() != str(condition_id).lower() or log.get('removed') is not False):
        raise ValueError('not a ConditionResolved log of this condition and module')
    return decode_uint_array(log['data'])
