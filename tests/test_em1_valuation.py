import pytest
from appl.em1_paper.valuation import liquidation_estimate, summarize_midpoint_history


def test_sampled_midpoint_drawdown_requires_complete_bounded_history():
    points = [
        {'timestamp': 100, 'equity': 1000., 'open_positions': 0},
        {'timestamp': 110, 'equity': 1100., 'open_positions': 1},
        {'timestamp': 120, 'equity': 990., 'open_positions': 1},
        {'timestamp': 130, 'equity': 1050., 'open_positions': 0},
    ]
    result = summarize_midpoint_history(points)
    assert result['max_drawdown'] == pytest.approx(0.1)
    assert 'not executable' in result['basis']


def test_sampled_midpoint_drawdown_is_unavailable_with_a_gap_while_open():
    points = [
        {'timestamp': 100, 'equity': 1000., 'open_positions': 1},
        {'timestamp': 200, 'equity': 900., 'open_positions': 1},
    ]
    assert summarize_midpoint_history(points)['max_drawdown'] is None


def test_sampled_midpoint_drawdown_is_unavailable_with_missing_marks():
    points = [
        {'timestamp': 100, 'equity': 1000., 'open_positions': 1},
        {'timestamp': 110, 'equity': None, 'open_positions': 1},
    ]
    assert summarize_midpoint_history(points)['max_drawdown'] is None


def test_sampled_midpoint_history_rejects_nonmonotonic_time():
    with pytest.raises(ValueError, match='nonmonotonic'):
        summarize_midpoint_history([
            {'timestamp': 100, 'equity': 1000., 'open_positions': 1},
            {'timestamp': 100, 'equity': 900., 'open_positions': 1},
        ])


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
