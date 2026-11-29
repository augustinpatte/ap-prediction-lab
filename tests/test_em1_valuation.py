import pytest
from appl.em1_paper.valuation import liquidation_estimate


def test_bid_depth_shared_and_missing_costs_are_not_zero():
    book={'verified':True,'received_at':100,'token_id':'t','condition_id':'m',
          'bids':[[.5,10],[.4,5]],'asks':[[.6,20]]}
    positions=[{'id':'a','market':'m','token_id':'t','shares':8}, {'id':'b','market':'m','token_id':'t','shares':10}]
    result=liquidation_estimate(positions,{'t':book},100,fee_rates={'t':.05})
    a,b=result['positions']
    assert a['status']=='fully_observed' and a['gross_proceeds']==4
    assert a['net_proceeds']==pytest.approx(3.9)
    assert b['status']=='partially_observed' and b['observed_quantity']==7 and b['gross_proceeds']==3
    assert a['theoretical_midpoint_value']==pytest.approx(8*.55)
    assert b['theoretical_midpoint_value']==pytest.approx(10*.55)
    assert not result['complete_net_valuation']
    assert liquidation_estimate(positions,{'t':book},100)['positions'][0]['net_proceeds'] is None
    assert liquidation_estimate(positions,{'t':book},200)['positions'][0]['status']=='unavailable'
    assert liquidation_estimate(positions,{'t':book},200)['positions'][0]['theoretical_midpoint_value'] is None
