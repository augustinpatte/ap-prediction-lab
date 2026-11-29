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


def test_calendar_periods_include_boundary_change_and_partial_flags():
    from datetime import datetime, timezone
    def ts(s):
        return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()
    def mark(s, value):
        return dict(timestamp=ts(s), cash=value, marked_value=0, deployed_capital=0, realized_pnl=value-100, unrealized_pnl=0)
    points = [mark('2026-01-31T12:00:00', 100), mark('2026-02-01T00:00:00', 110), mark('2026-02-02T12:00:00', 121)]
    report = summarize(points, [], [])
    assert report['monthly_returns']['2026-02'] == pytest.approx(.21)
    assert report['monthly_returns']['2026-01'] == 0
    assert report['calendar_periods']['monthly']['2026-01']['partial']
    assert report['calendar_periods']['monthly']['2026-02']['partial']


def test_return_regularity_tracks_flat_and_negative_periods():
    from datetime import datetime, timezone
    def mark(day,value):
        t=datetime.fromisoformat(day).replace(tzinfo=timezone.utc).timestamp()
        return dict(timestamp=t,cash=value,marked_value=0,deployed_capital=0,realized_pnl=value-100,unrealized_pnl=0)
    points=[mark('2026-01-01T00:00:00',100),mark('2026-02-01T00:00:00',90),mark('2026-04-01T00:00:00',99)]
    r=summarize(points,[],[])['return_regularity']
    assert r['negative_months']==1 and r['positive_months']==1
    assert r['flat_months']==2
    assert r['worst_month']==pytest.approx(-.1)
    assert r['daily_downside_deviation']>0
    assert len(r['rolling_returns']['7d'])>0


def test_inactive_months_require_activity_times_and_exclude_partial_months():
    from datetime import datetime, timezone
    def ts(s): return datetime.fromisoformat(s).replace(tzinfo=timezone.utc).timestamp()
    def point(s,value):
        return dict(timestamp=ts(s),cash=value,marked_value=0,deployed_capital=0,realized_pnl=0,unrealized_pnl=0)
    points=[point('2026-01-15T00:00:00',100),point('2026-04-15T00:00:00',110)]
    unknown=summarize(points,[],[])['return_regularity']
    assert unknown['inactive_full_months'] is None
    known=summarize(points,[],[],activity_timestamps=[ts('2026-03-03T00:00:00')])['return_regularity']
    assert known['inactive_full_months']==1  # February only; March had activity.
    assert known['arithmetic_average_monthly_return']==pytest.approx(.025)
    assert known['geometric_average_monthly_return']==pytest.approx(1.1**.25-1)


def test_drawdown_recovery_uses_observed_peak_and_separates_unrecovered_period():
    def point(t,equity):
        return dict(timestamp=t,cash=equity,marked_value=0,deployed_capital=0,realized_pnl=0,unrealized_pnl=0)
    report=summarize([point(0,100),point(10,90),point(20,110),point(30,100),point(40,105)],[],[])
    assert report['max_drawdown_marked']==pytest.approx(.1)
    assert report['drawdown_recovery']['longest_completed_seconds']==20
    assert report['drawdown_recovery']['current_underwater_seconds']==20


def test_realized_gross_and_assumed_fees_are_not_conflated():
    from appl.reporting.financial import realized_cost_breakdown
    settled=[({'payout':20},{'acquisition_notional':10,'fees':.2}),
             ({'payout':0},{'acquisition_notional':5,'fees':.1})]
    result=realized_cost_breakdown(settled)
    assert result['gross_pnl']==5 and result['assumed_fees']==pytest.approx(.3)
    assert result['gross_pnl']-result['assumed_fees']==pytest.approx(4.7)
    assert realized_cost_breakdown([({'payout':1},{})])['gross_pnl'] is None


def test_realized_concentration_keeps_losses_and_calendar_periods_distinct():
    from datetime import datetime, timezone
    from appl.reporting.financial import realized_concentration
    def ts(value): return datetime.fromisoformat(value).replace(tzinfo=timezone.utc).timestamp()
    values=[{'event_id':'a','received_at':ts('2026-01-31T23:00:00'),'realized_pnl':12},
            {'event_id':'a','received_at':ts('2026-02-01T00:00:00'),'realized_pnl':-2},
            {'event_id':'b','received_at':ts('2026-02-01T00:00:00'),'realized_pnl':5},
            {'event_id':'c','received_at':ts('2026-02-01T00:00:00'),'realized_pnl':-9}]
    result=realized_concentration(values)
    assert result['event']['net_pnl']=={'a':10,'b':5,'c':-9}
    assert result['event']['largest_positive_share']==pytest.approx(2/3)
    assert result['event']['negative_group_pnl']==-9
    assert result['month']['net_pnl']=={'2026-01':12,'2026-02':-6}
    assert result['month']['largest_positive_share']==1
    assert realized_concentration([])['event']['largest_positive_share'] is None
    unknown=realized_concentration([{'received_at':0,'realized_pnl':1}])
    assert unknown['missing_event_count']==1 and unknown['event']['largest_positive_share'] is None
    with pytest.raises(ValueError): realized_concentration([{'event_id':'x','received_at':0,'realized_pnl':float('nan')}])
