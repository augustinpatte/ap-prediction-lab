import pytest

from appl.em1_paper.allocation import cash_aware_plan, rank_candidates


def candidate(market, event, ask, ev, depth=1000, rate=.01, accepted=True, side='A'):
    return {'decision_id': f'{market}:{side}', 'market': market, 'event_id': event, 'side': side,
            'ask': ask, 'ev': ev, 'ceiling': .9, 'earliest_exec_ts': 100,
            'depth_under_ceiling': depth, 'rate': rate, 'accepted': accepted}


def test_rank_is_deterministic_by_edge_then_identity():
    items = [candidate('b', 'e2', .1, .2), candidate('a', 'e1', .1, .2), candidate('c', 'e3', .1, .3)]
    assert [item['market'] for item in rank_candidates(items)] == ['c', 'a', 'b']


def test_rejects_nonpositive_edge_and_above_ceiling():
    items = [candidate('a', 'e', .1, 0), candidate('b', 'e', .95, .1), candidate('c', 'e', .1, .1, accepted=False)]
    assert rank_candidates(items) == []


def test_cash_aware_plan_uses_cash_without_oversizing_one_position():
    items = [candidate(f'm{i}', f'e{i}', .1, .2) for i in range(20)]
    plan = cash_aware_plan(items, cash=1000, initial_capital=1000, max_position_fraction=.10)
    assert plan['deployed'] <= 1000 + 1e-9
    assert plan['cash_after'] >= 0
    assert all(item['cost'] <= 50 + 1e-9 for item in plan['allocations'])
    assert len(plan['allocations']) == 20


def test_event_cap_and_single_market_rules_are_preserved():
    items = [candidate('m1', 'e1', .1, .3), candidate('m1', 'e1', .1, .2), candidate('m2', 'e1', .1, .1)]
    plan = cash_aware_plan(items, cash=1000, initial_capital=1000, max_position_fraction=.10)
    assert len(plan['allocations']) == 1
    assert plan['event_exposure_after']['e1'] <= 50 + 1e-9
    assert {item['reason'] for item in plan['rejections']} == {'single_open_market', 'event_cap'}


def test_insufficient_depth_is_not_filled_by_assumption():
    items = [candidate('m', 'e', .1, .2, depth=2)]
    plan = cash_aware_plan(items, cash=1000, initial_capital=1000, min_shares=5)
    assert plan['allocations'] == []
    assert plan['rejections'][0]['reason'] == 'cash_shortage_or_insufficient_depth'


def test_zero_cash_allocates_nothing():
    items = [candidate('m', 'e', .1, .2)]
    plan = cash_aware_plan(items, cash=0, initial_capital=1000)
    assert plan['allocations'] == [] and plan['deployed'] == 0


def test_invalid_configuration_fails_closed():
    with pytest.raises(ValueError):
        cash_aware_plan([], cash=-1, initial_capital=1000)
    with pytest.raises(ValueError):
        cash_aware_plan([], cash=1000, initial_capital=1000, max_position_fraction=0)
