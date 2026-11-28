import pytest
from appl.reporting.financial import summarize


def test_manual_portfolio_fixture():
    points = [dict(timestamp=0, cash=100, marked_value=0, deployed_capital=0, realized_pnl=0, unrealized_pnl=0),
              dict(timestamp=86400, cash=50, marked_value=55, deployed_capital=50, realized_pnl=0, unrealized_pnl=5),
              dict(timestamp=172800, cash=103, marked_value=0, deployed_capital=0, realized_pnl=3, unrealized_pnl=0)]
    result = summarize(points, [dict(notional=50, costs=1, holding_seconds=86400), dict(notional=-54, costs=1)],
                       [dict(return_per_dollar=.1, weight=1), dict(return_per_dollar=-.1, weight=3)], rejected=2)
    assert result['total_net_return'] == pytest.approx(.03)
    assert result['event_weighted_return'] == pytest.approx(-.05)
    assert result['capital_days_deployed'] == 50
    assert result['capital_utilization_time_weighted'] == pytest.approx(50 / 105 / 2)
    assert result['max_drawdown_marked'] == pytest.approx(2 / 105)
    assert result['costs'] == 2 and result['rejected_opportunities'] == 2
    assert result['turnover_notional_over_initial_equity'] == pytest.approx(1.04)
