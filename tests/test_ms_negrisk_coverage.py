"""Regression tests (SYNTHETIC values) for the 2026-12-06 fixes.

1. A state-in-force quote was carried past the end of the downloaded day: the first experiment's only four simulated
   acquisitions were decided and filled on 17 November from an archive that ends on 16 November.
2. Neg-risk conditions need their own settlement adapter; the structure comes from the token ids, never the provider flag.
"""
import json

import pytest

from appl.em1_paper import genuine
from appl.em1_paper.engine import Engine
from appl.em1_paper.settlement import CTF, TOPIC, USDC_E, binary_position_id
from appl.multi_strategy import negrisk as N
from appl.multi_strategy import runner
from appl.multi_strategy import settlement as S
from test_ms_pipeline import DAY0, cell24, cid, mkt, q, table, toks
from vike_doc import response

QUESTION = '0x' + '5a' * 32
NCID = N.condition_id_of(N.NEG_RISK_ADAPTER, QUESTION)
NTOK = [binary_position_id(NCID, i, N.WRAPPED_COLLATERAL) for i in (1, 2)]
TS = 1_700_000_500


def pad(a):
    return '0x' + '0' * 24 + a[2:]


def nlog(a=0, b=1, oracle=N.NEG_RISK_ADAPTER, question=QUESTION, c=NCID):
    words = [2, 64, 2, a, b]
    return {'address': CTF, 'topics': [TOPIC, c, pad(oracle), question], 'data': '0x' + ''.join(x.to_bytes(32, 'big').hex() for x in words),
            'blockNumber': hex(100), 'removed': False, 'transactionHash': '0xabc', 'logIndex': '0x0'}


class Rpc:
    def __init__(self, log):
        self.log = log

    def call(self, method, params=None):
        if method == 'eth_getLogs':
            return [self.log]
        if method == 'eth_getTransactionReceipt':
            return {'status': '0x1', 'logs': [self.log]}
        return {'timestamp': hex(TS)}


def test_structure_is_read_from_the_ordered_token_ids():
    assert N.structure_of(NCID, NTOK) == N.NEGRISK
    assert N.structure_of(NCID, [binary_position_id(NCID, i, USDC_E) for i in (1, 2)]) == N.ORDINARY
    assert N.structure_of(NCID, NTOK[::-1]) is None and N.structure_of(NCID, ['1', '2']) is None


def test_neg_risk_resolution_verifies_and_settles_through_the_engine(tmp_path):
    e = Engine(tmp_path / 'a.db', None, arms=('S1-P0-T600',), research_mode=True)
    pos = {'shares': 10., 'total_acquisition_cost': 6., 'token_id': NTOK[1], 'opened_at': 1_700_000_000.}
    with e.db:
        e.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', ('p1', 'S1-P0-T600', NCID, 'ev', json.dumps(pos)))
    rep = S.settle_conditions([NCID], {NCID: NTOK}, S.ProofCache(tmp_path / 'p.jsonl'), [e], vike_get=lambda p: response(NCID, 100, TS),
                              rpc=Rpc(nlog()), latest_block=1000, permit=lambda r: (True, ''))
    assert rep['verified'] == 1 and rep['applied'] == 1
    assert json.loads(e.db.execute('SELECT payload FROM settlements').fetchone()[0])['payout'] == 10.0
    e.close()


@pytest.mark.parametrize('log,why', [(nlog(oracle='0x' + '77' * 20), 'oracle'), (nlog(question='0x' + '11' * 32), 'does not belong'),
                                     (nlog(1, 1), 'exactly one side')])
def test_neg_risk_adapter_refuses_foreign_oracle_question_or_split_payout(log, why):
    with pytest.raises(ValueError, match=why):
        N.verify_onchain_negrisk(log, 1000, NCID, NTOK, 1.0)


def test_ordinary_tokens_cannot_use_the_neg_risk_adapter_and_the_reverse():
    ordinary = [binary_position_id(NCID, i, USDC_E) for i in (1, 2)]
    with pytest.raises(ValueError, match='token mapping'):
        N.verify_onchain_negrisk(nlog(), 1000, NCID, ordinary, 1.0)
    with pytest.raises(ValueError, match='token mapping'):
        N.verifier_for(N.ORDINARY)(nlog(), 1000, NCID, NTOK, 1.0)
    with pytest.raises(ValueError, match='unsupported'):
        N.verifier_for('something-else')


def evidence(amount=500, usdc_source=N.WRAPPED_COLLATERAL, usdc_amount=500):
    red = {'address': CTF, 'topics': [N.REDEMPTION_TOPIC, pad(N.NEG_RISK_ADAPTER), pad(N.WRAPPED_COLLATERAL), '0x' + '00' * 32],
           'data': NCID + (96).to_bytes(32, 'big').hex() + amount.to_bytes(32, 'big').hex(), 'transactionHash': '0xabc'}
    move = lambda token, a, b, v: {'address': token, 'topics': [N.TRANSFER_TOPIC, pad(a), pad(b)], 'data': hex(v)}
    receipt = {'status': '0x1', 'logs': [red, move(N.WRAPPED_COLLATERAL, N.NEG_RISK_ADAPTER, '0x' + '00' * 20, amount),
                                         move(USDC_E, usdc_source, '0x' + '99' * 20, usdc_amount)]}
    return red, receipt


def test_collateral_evidence_requires_a_one_for_one_unwrap_into_usdce():
    assert N.verify_collateral_evidence(*evidence())['underlying'] == USDC_E
    for bad in (evidence(usdc_amount=499), evidence(usdc_source='0x' + '12' * 20)):
        with pytest.raises(ValueError, match='unwrap'):
            N.verify_collateral_evidence(*bad)


def quiet_world(cover_end):
    """One quote per token early on, then silence. The 24h decision is due at DAY0 + 3600."""
    m = dict(mkt(1), end=DAY0 + 90_000)
    rows = q(toks(1)[0], cid(1), .295, .305, stop=DAY0 + 20) + q(toks(1)[1], cid(1), .695, .705, stop=DAY0 + 20)
    tbl = table(rows)
    if cover_end is not None:
        for r in tbl.rows.values():
            r['coverage'] = (DAY0 * 1000, cover_end * 1000)
    return m, tbl


def positions(tmp_path, cover_end, mode='state_in_force', **kw):
    m, tbl = quiet_world(cover_end)
    runner.run_all([m], tbl, {'CAL70-24H': cell24()}, tmp_path, modes=(mode,), **kw)
    e = Engine(tmp_path / runner.db_name('CAL70-24H', mode), None, arms=runner.arms_for('CAL70-24H', mode), research_mode=True)
    out = (e.db.execute('SELECT count(*) FROM positions').fetchone()[0],
           [json.loads(r[0]) for r in e.db.execute('SELECT payload FROM decisions')])
    e.close()
    return out


def test_state_in_force_is_never_carried_past_the_end_of_the_recorded_days(tmp_path):
    n, _ = positions(tmp_path / 'legacy', None)
    assert n > 0                                                        # the old behaviour, kept only where no span is declared
    n, d = positions(tmp_path / 'bounded', DAY0 + 1000)                 # data ends before the decision
    assert n == 0 and d and not any(x['accepted'] for x in d) and all(x['reason'] == 'market_not_accepting_orders' for x in d)      # no usable book
    n, d = positions(tmp_path / 'between', DAY0 + 3600 + 100)           # decision covered, execution time not
    assert n == 0 and any(x['accepted'] for x in d)
    n, _ = positions(tmp_path / 'covered', DAY0 + 50_000)
    assert n > 0


def test_decisions_outside_the_registered_cohort_are_never_evaluated(tmp_path):
    n, d = positions(tmp_path / 'out', DAY0 + 50_000, window=(DAY0 + 10_000, DAY0 + 20_000))
    assert n == 0 and d == []
    n, d = positions(tmp_path / 'in', DAY0 + 50_000, window=(DAY0, DAY0 + 20_000))
    assert n > 0 and d


def test_event_weight_counts_only_earlier_accepted_signals_of_the_same_event(tmp_path):
    markets = [dict(mkt(i, event='fam:x' if i < 3 else 'fam:y'), end=DAY0 + 90_000 + i * 100) for i in (1, 2, 3)]
    rows = []
    for i in (1, 2, 3):
        rows += q(toks(i)[0], cid(i), .295, .305) + q(toks(i)[1], cid(i), .695, .705)
    runner.run_all(markets, table(rows), {'CAL70-24H': cell24()}, tmp_path, modes=('first_row_in_window',))
    e = Engine(tmp_path / runner.db_name('CAL70-24H', 'first_row_in_window'), None,
               arms=runner.arms_for('CAL70-24H', 'first_row_in_window'), research_mode=True)
    got = {r[0]: json.loads(r[1])['decision_weight'] for r in e.db.execute("SELECT market,payload FROM decisions WHERE arm='S1-P0-T600'")}
    assert got == {cid(1): 1.0, cid(2): 10 / 11, cid(3): 1.0}
    e.close()
