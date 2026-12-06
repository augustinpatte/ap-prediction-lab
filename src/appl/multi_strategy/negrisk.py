"""Settlement adapter for Polymarket neg-risk conditions (wrapped collateral), and structure detection.

What is established, and how (2026-12-06, read-only chain reads, evidence in reports/multi_strategy_2/):
  * Official source (github.com/Polymarket/neg-risk-ctf-adapter, read 2026-12-05): the NegRiskAdapter is the oracle of its
    conditions, conditionId = keccak256(adapter, questionId, 2), positions use the WrappedCollateral token as CTF
    collateral, and redemption unwraps it one for one into the underlying.
  * On chain: one redemption transaction by the adapter shows the CTF PayoutRedemption with collateral WCOL, the WCOL
    burn and an equal USDC.e transfer out of the WCOL contract (`verify_collateral_evidence`).
The provider's neg_risk flag is NOT used to choose the structure: it is 1 for conditions whose token ids are ordinary
USDC.e positions and which trade on the ordinary exchange. The structure is fixed by the token ids, because a CTF position
id is a hash that includes the collateral address.
"""
from __future__ import annotations

import math

from appl.em1_paper.settlement import CTF, USDC_E, binary_position_id, decode_resolution, verify_onchain_binary
from appl.ingestion.rpc import keccak256, topic0

NEG_RISK_ADAPTER = '0xd91e80cf2e7be2e162c6513ced06f1dd0da35296'
WRAPPED_COLLATERAL = '0x3a3bd7bb9528e159577f7c2e685cc81a765002e2'
REDEMPTION_TOPIC = topic0('PayoutRedemption(address,address,bytes32,bytes32,uint256[],uint256)')
TRANSFER_TOPIC = topic0('Transfer(address,address,uint256)')
ORDINARY, NEGRISK = 'ctf_usdce_binary', 'negrisk_wcol'


def _word_address(word) -> str:
    return '0x' + str(word)[-40:].lower()


def structure_of(condition_id, tokens):
    """ORDINARY, NEGRISK or None, from the ordered token ids alone."""
    got = [str(t) for t in tokens]
    for name, collateral in ((ORDINARY, USDC_E), (NEGRISK, WRAPPED_COLLATERAL)):
        if got == [binary_position_id(condition_id, i, collateral) for i in (1, 2)]:
            return name
    return None


def condition_id_of(oracle, question_id) -> str:
    packed = bytes.fromhex(oracle[2:]) + bytes.fromhex(question_id[2:]) + (2).to_bytes(32, 'big')
    return '0x' + keccak256(packed).hex()


def verify_collateral_evidence(redemption_log, receipt) -> dict:
    """Pure check of one adapter redemption: PayoutRedemption(redeemer=adapter, collateral=WCOL, payout) together with a
    WCOL burn by the adapter and a USDC.e transfer OUT OF the WCOL contract of exactly the same amount."""
    topics = redemption_log.get('topics') or []
    if (str(redemption_log.get('address', '')).lower() != CTF or len(topics) != 4 or str(topics[0]).lower() != REDEMPTION_TOPIC
            or _word_address(topics[1]) != NEG_RISK_ADAPTER or _word_address(topics[2]) != WRAPPED_COLLATERAL):
        raise ValueError('not an adapter redemption against the wrapped collateral')
    data = redemption_log['data'][2:]
    payout = int(data[128:192], 16)
    if payout <= 0:
        raise ValueError('redemption without a payout proves nothing')
    if receipt.get('status') != '0x1':
        raise ValueError('failed transaction')
    burn = unwrap = False
    for log in receipt.get('logs', []):
        t = log.get('topics') or []
        if len(t) != 3 or str(t[0]).lower() != TRANSFER_TOPIC or int(log['data'], 16) != payout:
            continue
        token, source, target = str(log['address']).lower(), _word_address(t[1]), _word_address(t[2])
        if token == WRAPPED_COLLATERAL and source == NEG_RISK_ADAPTER and int(target, 16) == 0:
            burn = True
        if token == USDC_E and source == WRAPPED_COLLATERAL:
            unwrap = True
    if not (burn and unwrap):
        raise ValueError('the one-for-one unwrap into USDC.e is not shown by this receipt')
    return {'adapter': NEG_RISK_ADAPTER, 'wrapped_collateral': WRAPPED_COLLATERAL, 'underlying': USDC_E, 'payout_units': payout,
            'transaction_hash': redemption_log.get('transactionHash'), 'condition_id': '0x' + data[:64]}


def verify_onchain_negrisk(log, latest_block, condition_id, tokens, received_at, confirmations=128):
    """Verify a finalized neg-risk resolution. Requires the adapter as oracle, a condition id that really is the adapter's
    condition for the logged question, wrapped-collateral token ids, and a one-hot payout."""
    result = decode_resolution(log, latest_block, confirmations)
    if not isinstance(received_at, (int, float)) or not math.isfinite(received_at) or received_at <= 0:
        raise ValueError('invalid evidence receipt time')
    if str(condition_id).lower() != result['condition_id']:
        raise ValueError('condition mismatch')
    if _word_address(log['topics'][2]) != NEG_RISK_ADAPTER:
        raise ValueError('the resolving oracle is not the neg-risk adapter')
    if condition_id_of(NEG_RISK_ADAPTER, result['question_id']) != result['condition_id']:
        raise ValueError('condition id does not belong to the adapter question')
    expected = [binary_position_id(result['condition_id'], i, WRAPPED_COLLATERAL) for i in (1, 2)]
    if [str(t) for t in tokens] != expected:
        raise ValueError('token mapping mismatch')
    if sorted(result['payout_fractions']) != [0.0, 1.0]:
        raise ValueError('a neg-risk question must resolve to exactly one side')
    return {**result, 'token_payouts': dict(zip(expected, result['payout_fractions'])), 'collateral': WRAPPED_COLLATERAL,
            'underlying': USDC_E, 'received_at': float(received_at), 'token_mapping_verified': True, 'accounting_eligible': True,
            'evidence_basis': 'finalized on-chain log with matching receipt; adapter oracle and wrapped-collateral token ids derived locally'}


def verifier_for(structure):
    """The verifier of a registered structure. Each one re-derives the token ids, so a wrong label cannot settle anything."""
    if structure in (None, ORDINARY):
        return verify_onchain_binary
    if structure == NEGRISK:
        return verify_onchain_negrisk
    raise ValueError(f'unsupported settlement structure {structure}')
