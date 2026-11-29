"""Transparent portfolio reporting for a no-external-cash-flow ledger.

Daily equity points are marks, not executable liquidation values. This module never annualizes returns.
"""
from datetime import datetime, timezone
from collections import defaultdict
from statistics import mean, median
import math


def realized_cost_breakdown(settlements):
    """Separate gross settled P&L and assumed acquisition fees when recorded."""
    gross=[];fees=[]
    for settlement,position in settlements:
        try:
            payout=float(settlement['payout']);notional=float(position['acquisition_notional']);fee=float(position['fees'])
            if not all(math.isfinite(x) for x in (payout,notional,fee)) or min(payout,notional,fee)<0:
                raise ValueError('invalid settlement cost')
        except (KeyError,TypeError,ValueError,OverflowError):
            return {'gross_pnl':None,'assumed_fees':None,'reason':'missing or invalid settled cost records'}
        gross.append(payout-notional);fees.append(fee)
    return {'gross_pnl':sum(gross),'assumed_fees':sum(fees),'reason':None}


def realized_concentration(settlements):
    """Group realized P&L by event and UTC month, without treating losses as profit.

    Concentration is the largest positive *net group* divided by the sum of
    positive net groups. Losses and unsettled positions are reported separately.
    """
    grouped = {'event': defaultdict(float), 'month': defaultdict(float)}
    missing_event = 0
    for item in settlements:
        pnl = float(item['realized_pnl'])
        ts = float(item['received_at'])
        if not math.isfinite(pnl) or not math.isfinite(ts):
            raise ValueError('non-finite settlement')
        event = item.get('event_id')
        if event is None or not str(event):
            missing_event += 1
        else:
            grouped['event'][str(event)] += pnl
        month = datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m')
        grouped['month'][month] += pnl
    result = {}
    for kind, values in grouped.items():
        gains = [v for v in values.values() if v > 0]
        total_gains = sum(gains)
        result[kind] = {'net_pnl':dict(sorted(values.items())),
                        'positive_group_pnl':total_gains,
                        'negative_group_pnl':sum(v for v in values.values() if v < 0),
                        'largest_positive_share':max(gains)/total_gains if total_gains else None}
    if missing_event:
        # A missing group could have changed the numerator and denominator.
        result['event']['largest_positive_share'] = None
    result['missing_event_count'] = missing_event
    result['scope'] = 'settled positions only; shares use positive net group P&L, not total net P&L'
    return result


def summarize(points, executions, events, rejected=0, activity_timestamps=None):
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
    returns, periods = calendar_returns(times, equity)
    peak = equity[0]
    drawdown = 0.0
    peak_time = times[0]
    underwater_since = None
    recoveries = []
    for timestamp, value in zip(times,equity):
        if value >= peak:
            if underwater_since is not None:
                recoveries.append(timestamp-underwater_since)
                underwater_since = None
            peak = value
            peak_time = timestamp
        elif underwater_since is None:
            underwater_since = peak_time
        drawdown = max(drawdown, 1 - value / peak)
    weight = sum(float(e['weight']) for e in events)
    if any(float(e['weight']) <= 0 for e in events):
        raise ValueError('event weights must be positive')
    event_return = sum(float(e['return_per_dollar']) * float(e['weight']) for e in events) / weight if events else None
    holdings = sorted(float(e['holding_seconds']) for e in executions if e.get('holding_seconds') is not None)
    monthly = list(returns['monthly'].values())
    daily = list(returns['daily'].values())
    monthly_detail = list(periods['monthly'].values())
    inactive_months = None
    if activity_timestamps is not None:
        active_months=set()
        for timestamp in activity_timestamps:
            timestamp=float(timestamp)
            if not math.isfinite(timestamp):
                raise ValueError('invalid activity timestamp')
            active_months.add(datetime.fromtimestamp(timestamp,timezone.utc).strftime('%Y-%m'))
        inactive_months=sum(not period['partial'] and month not in active_months
                            for month,period in periods['monthly'].items())
    rolling = {}
    for window in (7,30,90):
        rolling[str(window)+'d'] = {list(returns['daily'])[i]: math.prod(1+r for r in daily[i-window+1:i+1])-1
                                    for i in range(window-1,len(daily))}
    regularity = {'average_daily_return':mean(daily) if daily else None,
                  'daily_return_dispersion':math.sqrt(mean((x-mean(daily))**2 for x in daily)) if daily else None,
                  'daily_downside_deviation':math.sqrt(mean(min(x,0)**2 for x in daily)) if daily else None,
                  'median_monthly_return':median(monthly) if monthly else None,
                  'arithmetic_average_monthly_return':mean(monthly) if monthly else None,
                  'geometric_average_monthly_return':math.expm1(mean(math.log1p(x) for x in monthly)) if monthly and all(x>-1 for x in monthly) else None,
                  'positive_months':sum(p['net_pnl']>0 for p in monthly_detail),
                  'negative_months':sum(p['net_pnl']<0 for p in monthly_detail),
                  'flat_months':sum(p['net_pnl']==0 for p in monthly_detail),
                  'flat_months_note':'zero P&L does not establish no activity',
                  'inactive_full_months':inactive_months,
                  'inactive_months_note':'full UTC months with no recorded acquisition or settlement; partial months excluded' if activity_timestamps is not None else 'unavailable: activity timestamps not supplied',
                  'worst_week':min(returns['weekly'].values()) if returns['weekly'] else None,
                  'worst_month':min(monthly) if monthly else None,
                  'rolling_returns':rolling}
    return {'return_regularity':regularity,'start_timestamp': times[0], 'end_timestamp': times[-1], 'calendar_days': seconds / 86400,
            'total_net_return': equity[-1] / equity[0] - 1, 'capital_weighted_return': equity[-1] / equity[0] - 1,
            'capital_weighted_denominator': 'initial equity; no external cash flows', 'event_weighted_return': event_return,
            'event_weighted_denominator': weight, 'daily_marked_equity': [{'timestamp': t, 'equity': e} for t, e in zip(times, equity)],
            'daily_returns': returns['daily'], 'weekly_returns': returns['weekly'], 'monthly_returns': returns['monthly'],
            'calendar_periods': periods,
            'period_return_convention': 'UTC calendar periods, previous closing mark carried forward; first and last periods may be partial',
            'capital_utilization_time_weighted': utilization, 'capital_days_deployed': capital_days,
            'cash_availability': [float(p['cash']) for p in ordered], 'holding_seconds_sorted': holdings,
            'turnover_notional_over_initial_equity': sum(abs(float(x['notional'])) for x in executions) / equity[0],
            'realized_pnl': float(ordered[-1]['realized_pnl']), 'unrealized_pnl': float(ordered[-1]['unrealized_pnl']),
            'max_drawdown_marked': drawdown, 'costs': sum(float(x['costs']) for x in executions),
            'drawdown_recovery': {'longest_completed_seconds':max(recoveries) if recoveries else None,
                                  'current_underwater_seconds':times[-1]-underwater_since if underwater_since is not None else None,
                                  'basis':'observed marks with previous marks carried forward; not necessarily executable'},
            'rejected_opportunities': int(rejected), 'valuation_basis': 'provided marks; not executable liquidation'}


def calendar_returns(times, equity):
    """Allocate each observed equity change to its UTC calendar period.

    Marks between observations carry forward. A change recorded exactly at midnight
    belongs to the period starting at that midnight. Partial periods are flagged.
    """
    from datetime import timedelta
    kinds = ('daily', 'weekly', 'monthly')
    def boundary(dt, kind):
        day = dt.replace(hour=0, minute=0, second=0, microsecond=0)
        if kind == 'daily':
            return day
        if kind == 'weekly':
            return day - timedelta(days=day.weekday())
        return day.replace(day=1)
    def next_boundary(dt, kind):
        if kind == 'daily':
            return dt + timedelta(days=1)
        if kind == 'weekly':
            return dt + timedelta(days=7)
        return dt.replace(year=dt.year + (dt.month == 12), month=1 if dt.month == 12 else dt.month + 1)
    result, detail = {}, {}
    for kind in kinds:
        start = datetime.fromtimestamp(times[0], timezone.utc)
        end = datetime.fromtimestamp(times[-1], timezone.utc)
        b = boundary(start, kind)
        prev = equity[0]
        i = 1
        result[kind], detail[kind] = {}, {}
        while b <= end:
            nxt = next_boundary(b, kind)
            opening = prev
            while i < len(times) and times[i] < nxt.timestamp():
                prev = equity[i]
                i += 1
            key = b.strftime('%Y-%m-%d') if kind == 'daily' else (f'{b.isocalendar().year}-W{b.isocalendar().week:02}' if kind == 'weekly' else b.strftime('%Y-%m'))
            result[kind][key] = prev / opening - 1
            detail[kind][key] = {'opening_equity': opening, 'closing_equity': prev, 'net_pnl': prev - opening, 'partial': start > b or end < nxt}
            b = nxt
    return result, detail
