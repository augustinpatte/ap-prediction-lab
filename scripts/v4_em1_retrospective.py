"""Reconstruct the V3 flat-one-cent sensitivity from its preserved derived journal.

No A2 dataset or holdout is accessed. This is exploratory L2, not executable evidence.
"""
import collections
import bisect
import datetime as dt
import json
import statistics
from pathlib import Path
import numpy as np
from appl.entry_models.pricing import price_ceiling, ev_at
from appl.reporting.financial import summarize

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/v4_em1'

def utc(t): return dt.datetime.fromtimestamp(t, dt.timezone.utc).isoformat()
def write(name, value): (OUT / name).write_text(json.dumps(value, indent=2, allow_nan=False) + '\n')
def reconstruct(rows):
    out = []
    for r in rows:
        if r['reason'] in ('input_outside_valid_range', 'no_price_after_latency', 'no_model_for_horizon') or r.get('entry_price_A') is None or r.get('fee_rate') is None:
            continue
        p, q, ph, se, rate = (r[k] for k in ('observed_price_at_signal', 'entry_price_A', 'p_hat', 'se', 'fee_rate'))
        candidates = []
        for side, value, pt, px in (('A', ph, p, q), ('B', 1-ph, 1-p, 1-q)):
            ceiling = price_ceiling(value, se, 1, rate)
            ask = min(pt + .01, .999)
            candidates.append((ceiling is not None and ask <= ceiling + 1e-12, ev_at(value, ask, rate), side, px, ceiling))
        ok, _, side, px, ceiling = max(candidates, key=lambda c: c[:2])
        ask = min(px + .01, .999)
        if ok and ask <= ceiling + 1e-12:
            out.append({**r, 'side': side, 'assumed_ask': ask, 'reference': px, 'fee': rate * ask * (1-ask), 'ceiling': ceiling})
    return out

def portfolio(rows, capital, single=False):
    settled = [r for r in rows if r['y'] is not None and r.get('closed_ts') is not None and r['closed_ts'] > r['entry_grid_ts']]
    settled.sort(key=lambda r: (r['entry_grid_ts'], r['market_id'], r['horizon']))
    if not settled: return {'initial_capital': capital, 'note': 'no usable positions'}
    cash = float(capital); active = {}; seen = set(); timeline = []; trades = []; profits = collections.defaultdict(float); refused = collections.Counter(); max_open = 0; max_event = 0
    realized = 0.0; fees = 0.0; gross = 0.0; bought = 0.0; wins = 0
    events = sorted([(r['entry_grid_ts'], 1, i, r) for i,r in enumerate(settled)] + [(r['closed_ts'], 0, i, r) for i,r in enumerate(settled)])
    def mark(t):
        deployed = sum(v['cost'] for v in active.values())
        point = dict(timestamp=float(t), cash=cash, marked_value=deployed, deployed_capital=deployed, realized_pnl=realized, unrealized_pnl=0.)
        if timeline and timeline[-1]['timestamp'] == float(t): timeline[-1] = point
        else: timeline.append(point)
    mark(events[0][0] - 1)
    for t, kind, i, r in events:
        if kind == 0:
            if i not in active: continue
            x = active.pop(i); payout = x['shares'] * (r['y'] if r['side'] == 'A' else 1-r['y'])
            cash += payout; pnl = payout-x['cost']; realized += pnl; profits[r['event_id']] += pnl
            trades[x['trade_index']]['holding_seconds'] = t-r['entry_grid_ts']
        else:
            if single and r['market_id'] in seen: refused['single_market'] += 1; continue
            stake = capital * .01; shares = stake / r['assumed_ask']; fee = shares*r['fee']; cost = stake+fee
            if shares < 5: refused['minimum_shares'] += 1; continue
            if cash + 1e-9 < cost: refused['cash'] += 1; continue
            cash -= cost; fees += fee; bought += cost; wins += int((r['y'] if r['side']=='A' else 1-r['y']) > .5); gross += shares*((r['y'] if r['side']=='A' else 1-r['y'])-r['reference'])
            trades.append({'notional': cost, 'costs': fee + shares*(r['assumed_ask']-r['reference'])})
            active[i] = {'shares':shares,'cost':cost,'event':r['event_id'],'trade_index':len(trades)-1}; seen.add(r['market_id'])
            max_open=max(max_open,len(active)); by_event=collections.defaultdict(float)
            for v in active.values(): by_event[v['event']] += v['cost']
            max_event=max(max_event,max(by_event.values()))
        mark(t)
    report=summarize(timeline,trades,[],sum(refused.values()))
    daily=[]; peak=capital
    times=[p['timestamp'] for p in timeline]
    for day, period in report['calendar_periods']['daily'].items():
        boundary=dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc).timestamp()+86400
        idx=bisect.bisect_left(times,boundary)-1; point=timeline[max(0,idx)]; equity=period['closing_equity']; peak=max(peak,equity)
        daily.append({'date':day,'equity':equity,'cash':point['cash'],'committed':point['deployed_capital'],'drawdown':1-equity/peak})
    daily_values=sorted(report['daily_returns'].values()); tail=daily_values[:max(1, int(np.ceil(len(daily_values)*.05)))]
    report.update(daily_curve=daily, win_rate=wins/len(trades) if trades else None, median_holding_seconds=statistics.median([t['holding_seconds'] for t in trades if 'holding_seconds' in t]) if trades else None, mean_holding_seconds=statistics.mean([t['holding_seconds'] for t in trades if 'holding_seconds' in t]) if trades else None, daily_expected_shortfall_5pct=statistics.mean(tail), top5_event_profit_usd=sorted(profits.values(),reverse=True)[:5],
                  initial_capital=capital, final_cash=cash, final_equity=cash, realized_net_profit=realized, gross_profit_before_spread_and_fee=gross, fees=fees, spread_and_fees=sum(x['costs'] for x in trades), executed=len(trades), refused=dict(refused), max_concurrent_positions=max_open, max_same_event_committed_usd=max_event, total_acquisition_capital=bought, return_on_deployed_capital=realized/bought if bought else None, unique_executed_events=len(profits), profit_concentration_top5_share=(sum(sorted(profits.values(), reverse=True)[:5])/realized if realized > 0 else None), valuation_basis='cost basis for open positions; ignores unrealized market movement, so drawdown is settlement-only and not market risk', excluded_unsettled_or_after_close=len(rows)-len(settled))
    return report

def main():
    rows=[json.loads(x) for x in (ROOT/'data/derived/v3/journal_a2.jsonl').open()]; a=reconstruct(rows); s=[r for r in a if r['y'] is not None]
    if (len(a),len(s),len({r['event_id'] for r in s})) != (2524,2517,599): raise ValueError('reconstruction does not match published aggregates')
    calc=lambda r: ((r['y'] if r['side']=='A' else 1-r['y'])-r['assumed_ask']-r['fee'])/(r['assumed_ask']+r['fee'])
    grouped=collections.defaultdict(list)
    for r in s: grouped[r['event_id']].append(calc(r))
    est=statistics.mean(statistics.mean(v) for v in grouped.values())
    published=json.loads((ROOT/'reports/v3/entry_price_analysis.json').read_text())['a2_scenarios']['optimistic_flat_half_spread_1c']['economics']['a2']['economics']
    if abs(est-published['net_per_dollar']['est'])>1e-10: raise ValueError('event-weighted return mismatch')
    late=[r for r in s if r['entry_grid_ts']-r['earliest_exec_ts']>300]
    analysis={'label':'L2 retrospective exploratory; reconstructed from preserved A2 derived journal, assumed execution; not independent', 'accepted':len(a), 'settled':len(s),'unsettled':len(a)-len(s),'events':len(grouped), 'markets':len({r['market_id'] for r in s}), 'first_decision_utc':utc(min(r['decision_ts'] for r in s)),'last_decision_utc':utc(max(r['decision_ts'] for r in s)), 'event_weighted_return':est,'published_statistics':published, 'categories':dict(collections.Counter(r['category'] for r in s)), 'horizons':dict(collections.Counter(r['horizon'] for r in s)), 'side_counts':dict(collections.Counter(r['side'] for r in s)), 'same_market_repeated_signals':len(s)-len({r['market_id'] for r in s}), 'waiting_over_300s':len(late),'after_recorded_close':sum(r['closed_ts']<=r['entry_grid_ts'] for r in s if r.get('closed_ts') is not None),'extreme_entry_at_least_90c':sum(r['assumed_ask']>=.9 for r in s), 'fee_model':'fee per share = category rate * ask * (1-ask), historical validity unverified', 'related_event_limit':'event_id used as cluster; broader related groups unavailable', 'selection_warning':'one of several post hoc sensitivity scenarios; nominal interval not selection adjusted'}
    write('original_443_analysis.json',analysis)
    allp={str(c):portfolio(a,c) for c in (100,500,1000,5000,10000)}; robustness={str(c):portfolio(a,c,True) for c in (100,500,1000,5000,10000)}
    for result in list(allp.values())+list(robustness.values()):
        result.pop('daily_marked_equity',None); result.pop('cash_availability',None); result.pop('holding_seconds_sorted',None)
    write('portfolio_results.json',{'evidence':'L2 retrospective exploratory, assumed execution, cost-basis marks','repeated_horizons':allp,'single_market_robustness':robustness,'limitations':['unsettled positions excluded; actual settlement availability unknown','recorded depth absent','selection is based on previously examined outcomes','mark-to-market and true drawdown unavailable']})
    for kind in ('daily','weekly','monthly'): write(kind+'_returns.json',{'evidence':'L2 retrospective cost-basis marks', 'capital_1000':allp['1000'].get('calendar_periods',{}).get(kind,{}), **({'equity_cash_committed_drawdown':allp['1000']['daily_curve']} if kind=='daily' else {})})
    write('capital_utilization.json',{'evidence':'L2 retrospective cost-basis marks','portfolios':{k:{x:v.get(x) for x in ('capital_utilization_time_weighted','capital_days_deployed','max_concurrent_positions','max_same_event_committed_usd')} for k,v in allp.items()}})
    print(json.dumps({'analysis':analysis,'portfolio_1000':{k:allp['1000'].get(k) for k in ('executed','realized_net_profit','final_cash','max_drawdown_marked','refused','max_concurrent_positions')}},indent=2))
if __name__=='__main__':main()
