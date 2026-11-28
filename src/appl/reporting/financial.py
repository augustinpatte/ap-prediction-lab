"""Transparent portfolio reporting for a no-external-cash-flow ledger.

Daily equity points are marks, not executable liquidation values. This module never annualizes returns.
"""
from datetime import datetime, timezone
from collections import defaultdict


def summarize(points, executions, events, rejected=0):
    """Points contain timestamp, cash, marked_value, deployed_capital, realized_pnl and unrealized_pnl.

    Executions contain signed notional, costs and optional holding_seconds. Event returns contain
    return_per_dollar and a prespecified positive weight. No external deposits or withdrawals are allowed.
    """
    if len(points) < 2:
        raise ValueError('at least two marked points required')
    ordered = sorted(points, key=lambda p: p['timestamp'])
    times = [float(p['timestamp']) for p in ordered]
    if any(b <= a for a, b in zip(times, times[1:])):
        raise ValueError('timestamps must be distinct')
    equity = [float(p['cash']) + float(p['marked_value']) for p in ordered]
    if any(x <= 0 for x in equity):
        raise ValueError('equity must be positive')
    seconds = times[-1] - times[0]
    capital_days = sum(float(p['deployed_capital']) * (b-a) / 86400 for p, a, b in zip(ordered, times, times[1:]))
    utilization = sum(float(p['deployed_capital']) / e * (b-a) for p, e, a, b in zip(ordered, equity, times, times[1:])) / seconds
    groups = {'weekly': defaultdict(list), 'monthly': defaultdict(list)}
    for t, e in zip(times, equity):
        dt = datetime.fromtimestamp(t, timezone.utc)
        iso = dt.isocalendar()
        groups['weekly'][f'{iso.year}-W{iso.week:02}'].append(e)
        groups['monthly'][dt.strftime('%Y-%m')].append(e)
    returns = {kind: {k: (v[-1] / v[0] - 1 if len(v) > 1 else None) for k, v in cells.items()} for kind, cells in groups.items()}
    peak = equity[0]
    drawdown = 0.0
    for value in equity:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    weight = sum(float(e['weight']) for e in events)
    if any(float(e['weight']) <= 0 for e in events):
        raise ValueError('event weights must be positive')
    event_return = sum(float(e['return_per_dollar']) * float(e['weight']) for e in events) / weight if events else None
    holdings = sorted(float(e['holding_seconds']) for e in executions if e.get('holding_seconds') is not None)
    return {'start_timestamp': times[0], 'end_timestamp': times[-1], 'calendar_days': seconds / 86400,
            'total_net_return': equity[-1] / equity[0] - 1, 'capital_weighted_return': equity[-1] / equity[0] - 1,
            'capital_weighted_denominator': 'initial equity; no external cash flows', 'event_weighted_return': event_return,
            'event_weighted_denominator': weight, 'daily_marked_equity': [{'timestamp': t, 'equity': e} for t, e in zip(times, equity)],
            'weekly_returns': returns['weekly'], 'monthly_returns': returns['monthly'],
            'period_return_convention': 'first to last available mark within each calendar period; partial periods are not extrapolated',
            'capital_utilization_time_weighted': utilization, 'capital_days_deployed': capital_days,
            'cash_availability': [float(p['cash']) for p in ordered], 'holding_seconds_sorted': holdings,
            'turnover_notional_over_initial_equity': sum(abs(float(x['notional'])) for x in executions) / equity[0],
            'realized_pnl': float(ordered[-1]['realized_pnl']), 'unrealized_pnl': float(ordered[-1]['unrealized_pnl']),
            'max_drawdown_marked': drawdown, 'costs': sum(float(x['costs']) for x in executions),
            'rejected_opportunities': int(rejected), 'valuation_basis': 'provided marks; not executable liquidation'}
