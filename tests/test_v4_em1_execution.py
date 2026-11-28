import pytest
from appl.v4_em1.execution import execute


def decision():
    return dict(accepted=True,earliest_exec_ts=700,ceiling=.5,rate=.05)


def book(asks=None):
    return dict(verified=True,received_at=700,bids=[(.39,30)],asks=asks or [(.4,4),(.49,5),(.51,100)])


def test_depth_is_finite_and_price_ceiling_applies_to_every_level():
    x=execute(decision(),book(),700,True,100)
    assert x['executed'] and x['shares']==9
    assert len(x['levels'])==2 and x['total_acquisition_cost'] < 100
    assert x['fees'] > 0


def test_rejects_missing_liquidity_closed_market_and_stale_execution():
    assert execute(decision(),book([(.4,4)]),700,True,100)['reason']=='insufficient_depth_or_budget'
    assert execute(decision(),book(),700,False,100)['reason']=='market_not_accepting_orders'
    assert execute(decision(),book(),761,True,100)['reason']=='outside_execution_window'
    assert execute(decision(),{**book(),'verified':False},700,True,100)['reason']=='missing_or_invalid_execution_book'


def test_first_valid_book_cannot_skip_an_unfavorable_price():
    from appl.v4_em1.execution import execute_first
    first = book([(.51, 100)])
    later = {**book([(.40, 100)]), 'received_at': 701}
    result = execute_first(decision(), [dict(observed_ts=701, book=later, accepting_orders=True),
                                        dict(observed_ts=700, book=first, accepting_orders=True)], 100)
    assert not result['executed']
    assert result['reason'] == 'insufficient_depth_or_budget'
    assert result['execution_observed_ts'] == 700
