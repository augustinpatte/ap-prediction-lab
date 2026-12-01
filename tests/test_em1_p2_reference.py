"""Regression tests for the P2 definition drift (two different event-cap rules)."""
import importlib.util
import json
from pathlib import Path

import pytest

from appl.em1_paper.engine import Engine, arm_policy, make_arms

JOURNAL = Path('data/derived/v3/journal_a2.jsonl')


def _script():
    spec = importlib.util.spec_from_file_location('ac', 'scripts/em1_allocation_comparison.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _row(i, event, ask_px=.5, y=1):
    return {'market_id': f'm{i}', 'event_id': event, 'entry_grid_ts': 1000. + i, 'closed_ts': 5000. + i,
            'y': y, 'assumed_ask': ask_px, 'fee': .0, 'side': 'A', 'horizon': '1h'}


def test_p2r_rejects_whole_position_that_would_exceed_cap_but_p2_tops_up():
    ac = _script()
    # $10 stakes at 1 percent: the sixth position in one event would need $60 total.
    rows = [_row(i, 'e1') for i in range(7)]
    reference = ac.simulate(rows, .01, 'P2R')
    topup = ac.simulate(rows, .01, 'P2')
    assert reference['executed'] == 5            # five full $10 positions fill $50 exactly
    assert topup['executed'] == 5
    # Make the stake not divide the cap: $20 stakes, cap $50 -> 2 full + one $10 top-up under P2 only.
    reference = ac.simulate(rows, .02, 'P2R')
    topup = ac.simulate(rows, .02, 'P2')
    assert reference['executed'] == 2
    assert topup['executed'] == 3
    assert topup['total_acquisition_cost'] == pytest.approx(50.)
    assert reference['total_acquisition_cost'] == pytest.approx(40.)


def test_policies_have_distinct_definitions():
    ac = _script()
    assert ac.POLICY_DEFINITIONS['P2R'] != ac.POLICY_DEFINITIONS['P2']
    assert arm_policy('S1-P2R-T600') == 'P2R'
    assert arm_policy('S1-P2-T600') == 'P2'
    assert 'P2R' not in make_arms()[0]          # opt-in only; default arms unchanged
    assert make_arms(policies=('P2R',))


@pytest.mark.skipif(not JOURNAL.exists(), reason='consumed A2 journal not present')
def test_original_p2_reference_is_reproduced_exactly():
    ac = _script()
    rows = [json.loads(line) for line in JOURNAL.open()]
    selected = ac.reconstruct(rows)
    assert len(selected) == 2524
    reference = ac.simulate(selected, .01, 'P2R')
    assert reference['executed'] == 1520
    assert reference['realized_net_profit'] == pytest.approx(1182.06, abs=.01)
    partial = ac.simulate(selected, .01, 'P2')
    assert partial['executed'] == 1698
    assert partial['realized_net_profit'] == pytest.approx(1200.06, abs=.01)
    # P0 and P1 are unchanged by the correction (P1 now uses open positions, as the original did).
    assert ac.simulate(selected, .01, 'P0')['realized_net_profit'] == pytest.approx(1469.88, abs=.01)
    assert ac.simulate(selected, .01, 'P1')['realized_net_profit'] == pytest.approx(902.59, abs=.01)


def _engine_with_open_event_cost(tmp_path, bundle, arm, used):
    from tests.test_em1_paper_engine import market, evaluate
    engine = Engine(tmp_path / f'{arm}.db', bundle, arms=(arm,))
    engine.admit(market(), 0)
    evaluate(engine)
    position = {'market': 'other', 'event_id': 'e', 'total_acquisition_cost': used}
    engine.db.execute('INSERT INTO positions VALUES (?,?,?,?,?,0)', ('existing', arm, 'other', 'e', json.dumps(position)))
    engine.db.commit()
    return engine


@pytest.fixture
def bundle():
    from appl.entry_models.em1 import Bundle
    manifest = json.loads(Path('experiments/manifests/frozen_v3_candidates.json').read_text())
    return Bundle.from_state(manifest['body']['entry_model'])


def test_engine_p2r_rejects_and_p2_partially_fills_when_cap_is_nearly_used(tmp_path, bundle):
    from tests.test_em1_paper_engine import book
    # $45 already used in the event; a $10 position would need $55 against the $50 cap.
    p2r = _engine_with_open_event_cost(tmp_path, bundle, 'P2R-T300', 45.)
    assert p2r.attempt('P2R-T300:m:1h', 'b', book(6700), 6700, True)['reason'] == 'event_cap'
    p2r.close()
    p2 = _engine_with_open_event_cost(tmp_path, bundle, 'P2-T300', 45.)
    result = p2.attempt('P2-T300:m:1h', 'b', book(6700), 6700, True)
    assert result['executed'] and result['total_acquisition_cost'] <= 5.0001
    p2.close()


def test_cash_aware_policy_holds_cash_for_a_better_ranked_scheduled_acquisition(tmp_path, bundle):
    """Two decided acquisitions compete for cash that only covers one full allocation."""
    from tests.test_em1_paper_engine import market, evaluate, book
    engine = Engine(tmp_path / 'pc.db', bundle, arms=('S1-PC-T300',))
    second = market('m2', 'e2'); second['tokens'] = ['333', '444']
    engine.admit(market('m1', 'e1'), 0); engine.admit(second, 0)
    evaluate(engine, 'm1'); evaluate(engine, 'm2')
    base = json.loads(engine.db.execute("SELECT payload FROM decisions WHERE id='S1-PC-T300:m1:1h'").fetchone()[0])
    worse = dict(base, se=base['se'] + .2)                 # larger uncertainty => lower adjusted edge
    engine.db.execute("UPDATE decisions SET payload=? WHERE id='S1-PC-T300:m2:1h'", (json.dumps(worse | {'market': 'm2'}),))
    engine.db.execute("UPDATE cash SET amount=15")         # enough for one $10 allocation plus change, not two
    engine.db.commit()
    assert engine.uncertainty_adjusted_edge(base) > engine.uncertainty_adjusted_edge(worse)
    # the WORSE one reaches its book first: it may only use cash not reserved for the better one
    low = engine.attempt('S1-PC-T300:m2:1h', 'b2', book(6700), 6700, True)
    assert low['executed'] and low['total_acquisition_cost'] <= 5.0001, low
    high = engine.attempt('S1-PC-T300:m1:1h', 'b1', book(6700), 6700, True)
    assert high['executed'] and high['total_acquisition_cost'] > 9.0
    assert engine.db.execute("SELECT amount FROM cash").fetchone()[0] >= -1e-9
    engine.close()


def test_cash_aware_policy_never_borrows_or_loosens_admission(tmp_path, bundle):
    from tests.test_em1_paper_engine import market, evaluate, book
    engine = Engine(tmp_path / 'pc2.db', bundle, arms=('S1-PC-T300',))
    engine.admit(market(), 0); evaluate(engine)
    engine.db.execute("UPDATE cash SET amount=0"); engine.db.commit()
    assert engine.attempt('S1-PC-T300:m:1h', 'b', book(6700), 6700, True)['reason'] == 'cash_shortage'
    engine.close()
