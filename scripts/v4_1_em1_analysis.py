"""Exploratory analysis of the already-authorized V3 derived journal only."""
import collections, datetime as dt, importlib.util, json, math, statistics
from pathlib import Path
import numpy as np
from appl.entry_models.pricing import price_ceiling, ev_at
from appl.reporting.financial import summarize

ROOT=Path(__file__).resolve().parents[1]; OUT=ROOT/'reports/v4_1_em1'
spec=importlib.util.spec_from_file_location('benchmark',ROOT/'scripts/v4_em1_retrospective.py'); old=importlib.util.module_from_spec(spec); spec.loader.exec_module(old)
def month(t): return dt.datetime.fromtimestamp(t,dt.timezone.utc).strftime('%Y-%m')
def dump(name,obj): (OUT/name).write_text(json.dumps(obj,indent=2,allow_nan=False)+'\n')
def avg(x): return statistics.mean(x) if x else None

def simulate(rows, rule='P0'):
    # Matches the benchmark's outcome-based exclusions and close-time proxy, including its biases.
    usable=[r for r in rows if r.get('y') is not None and r.get('closed_ts') is not None and r['closed_ts']>r['entry_grid_ts']]
    usable.sort(key=lambda r:(r['entry_grid_ts'],r['market_id'],r['horizon']))
    if not usable:return {'executed':0,'realized_net_profit':0,'final_equity':1000},[]
    events=sorted([(r['entry_grid_ts'],1,i,r) for i,r in enumerate(usable)]+[(r['closed_ts'],0,i,r) for i,r in enumerate(usable)])
    cash=1000.; active={}; profits=collections.defaultdict(float); refusal=collections.Counter(); trades=[]; timeline=[]; realized=0.; max_event=max_open=0
    def mark(t):
        dep=sum(x['cost'] for x in active.values()); point=dict(timestamp=float(t),cash=cash,marked_value=dep,deployed_capital=dep,realized_pnl=realized,unrealized_pnl=0.)
        if timeline and timeline[-1]['timestamp']==float(t):timeline[-1]=point
        else: timeline.append(point)
    mark(events[0][0]-1)
    for t,kind,i,r in events:
        if kind==0:
            if i not in active:continue
            x=active.pop(i); payout=x['shares']*(r['y'] if r['side']=='A' else 1-r['y']); pnl=payout-x['cost']; cash+=payout; realized+=pnl;profits[r['event_id']]+=pnl
            trades[x['index']].update(pnl=pnl,payout=payout)
        else:
            if rule in ('P1','P3') and any(x['market']==r['market_id'] for x in active.values()):refusal['open_market']+=1;continue
            shares=10/r['assumed_ask']; cost=10+shares*r['fee']
            if rule in ('P2','P3') and sum(x['cost'] for x in active.values() if x['event']==r['event_id'])+cost>50+1e-9:refusal['event_cap']+=1;continue
            if shares<5:refusal['minimum_shares']+=1;continue
            if cost>cash+1e-9:refusal['cash']+=1;continue
            cash-=cost;trades.append(dict(row=r,cost=cost,shares=shares,notional=cost,costs=shares*r['fee'],holding_seconds=r['closed_ts']-r['entry_grid_ts']))
            active[i]=dict(cost=cost,shares=shares,event=r['event_id'],market=r['market_id'],index=len(trades)-1)
            max_open=max(max_open,len(active));by=collections.defaultdict(float)
            for x in active.values():by[x['event']]+=x['cost']
            max_event=max(max_event,max(by.values()))
        mark(t)
    report=summarize(timeline,trades,[],sum(refusal.values())); pnls=sorted(profits.values(),reverse=True)
    report.update(executed=len(trades),realized_net_profit=realized,final_equity=cash,unique_executed_events=len(profits),refused=dict(refusal),max_concurrent_positions=max_open,max_same_event_committed_usd=max_event,top5_event_profit_usd=sum(pnls[:5]),top5_profit_share=sum(pnls[:5])/realized if realized>0 else None,total_acquisition_capital=sum(t['cost'] for t in trades),median_holding_days=statistics.median([t['holding_seconds']/86400 for t in trades]),valuation_basis='cost-basis; close timestamp proxy; excludes unresolved; no executable marks',event_profits=dict(profits))
    report.pop('daily_marked_equity');report.pop('cash_availability');report.pop('holding_seconds_sorted')
    return report,trades

def main():
    rows=[json.loads(s) for s in (ROOT/'data/derived/v3/journal_a2.jsonl').open()]; selected=old.reconstruct(rows); settled=[r for r in selected if r['y'] is not None]
    assert (len(rows),len(selected),len(settled))==(12005,2524,2517)
    arm_counts=collections.Counter(); diffs=[]; econ=collections.defaultdict(list)
    for r in rows:
        if r.get('reason') in ('input_outside_valid_range','no_price_after_latency','no_model_for_horizon') or r.get('entry_price_A') is None or r.get('fee_rate') is None:continue
        p=r['observed_price_at_signal']; ph=r['p_hat']; se=r['se']; rate=r['fee_rate']; checks=[]
        for side,value,pt in [('A',ph,p),('B',1-ph,1-p)]:
            ask=min(pt+.01,.999); c=price_ceiling(value,se,1,rate); ok=c is not None and ask<=c+1e-12; checks.append(ok);econ[side].append(ev_at(value,ask,rate)-se)
        arm_counts['evaluated']+=1
        for side,ok in zip(('A','B'),checks):arm_counts[side+'_decision_eligible']+=int(ok)
        arm_counts['neither']+=int(not any(checks));arm_counts['both']+=int(all(checks));diffs.append(ph-p)
    results={}; tradesets={}
    for rule in ['P0','P1','P2','P3']:
        results[rule],tradesets[rule]=simulate(selected,rule)
    baseline=json.loads((ROOT/'reports/v4_em1/portfolio_results.json').read_text())['repeated_horizons']['1000']
    assert abs(results['P0']['realized_net_profit']-baseline['realized_net_profit'])<1e-7 and results['P0']['executed']==baseline['executed']
    t=tradesets['P0']; months=list(results['P0']['calendar_periods']['monthly'])
    decom={}
    for basis in ('entry','settlement'):
        data={}
        for m in months:
            obs=[r for r in rows if month(r['decision_ts'])==m]; sig=[r for r in selected if month(r['decision_ts'])==m]; tx=[x for x in t if month(x['row']['entry_grid_ts'] if basis=='entry' else x['row']['closed_ts'])==m]
            ep=collections.defaultdict(list); eventprofit=collections.defaultdict(float)
            for x in tx:
                ep[x['row']['event_id']].append(x['pnl']/x['cost']);eventprofit[x['row']['event_id']]+=x['pnl']
            n=len(tx); cost=sum(x['cost'] for x in tx); pnl=sum(x['pnl'] for x in tx)
            start=dt.datetime.fromisoformat(m+'-01').replace(tzinfo=dt.timezone.utc)
            end=start.replace(year=start.year+(start.month==12),month=1 if start.month==12 else start.month+1)
            start_ts,end_ts=start.timestamp(),end.timestamp(); exposure=collections.defaultdict(list); capital_days=0.
            for z in t:
                a=max(start_ts,z['row']['entry_grid_ts']);b=min(end_ts,z['row']['closed_ts'])
                if b>a:
                    capital_days+=z['cost']*(b-a)/86400
                    exposure[z['row']['event_id']].extend([(a,z['cost']),(b,-z['cost'])])
            peak=0.
            for changes in exposure.values():
                current=0.
                for _,change in sorted(changes,key=lambda v:(v[0],v[1])):
                    current+=change;peak=max(peak,current)
            data[m]=dict(observed_markets=len({r['market_id'] for r in obs}),eligible_markets=len({r['market_id'] for r in sig}),candidate_signals=len(sig),independent_event_clusters=len(ep),executions=n,total_acquisition_cost=cost,capital_days_cohort=sum(x['cost']*x['holding_seconds']/86400 for x in tx),calendar_capital_days_all_positions=capital_days,average_holding_days=avg([x['holding_seconds']/86400 for x in tx]),win_rate=avg([float(x['payout']>0) for x in tx]),event_weighted_return=avg([avg(v) for v in ep.values()]),return_on_acquisition_cost=pnl/cost if cost else None,cohort_net_pnl=pnl,average_cost=cost/n if n else None,top5_event_profit=sum(sorted(eventprofit.values(),reverse=True)[:5]),capital_utilization_initial_capital=capital_days/(1000*(end_ts-start_ts)/86400),maximum_same_event_exposure=peak,related_event_exposure=None)
        decom[basis]=data
    event_profits=results['P0']['event_profits']; rank=sorted(event_profits,key=event_profits.get,reverse=True); stress={}
    for m in ['2025-10','2025-11','2025-12','2025-Q4']:
        for basis in ['entry','settlement']:
            target={'2025-10','2025-11','2025-12'} if m=='2025-Q4' else {m}
            filtered=[r for r in selected if month(r['entry_grid_ts'] if basis=='entry' else r['closed_ts']) not in target] if basis=='entry' else [r for r in selected if r.get('closed_ts') is None or month(r['closed_ts']) not in target]
            x,_=simulate(filtered);stress[m+'_'+basis]={k:x.get(k) for k in ('executed','realized_net_profit','total_net_return','unique_executed_events')}
    for n in (1,5,10):
        x,_=simulate([r for r in selected if r['event_id'] not in set(rank[:n])]);stress['exclude_top_'+str(n)+'_original_events']={k:x.get(k) for k in ('executed','realized_net_profit','total_net_return','unique_executed_events')}
    for cat in ('sports','non_sports'):
        x,_=simulate([r for r in selected if (r['category']=='sports')==(cat=='sports')]);stress[cat]={k:x.get(k) for k in ('executed','realized_net_profit','total_net_return','unique_executed_events')}
    ret=results['P0']; mr=list(ret['monthly_returns'].values()); wr=list(ret['weekly_returns'].values()); dr=list(ret['daily_returns'].values()); x=np.arange(len(dr)+1); equity=np.array([1000]+[v['closing_equity'] for v in ret['calendar_periods']['daily'].values()]); slope,intercept=np.polyfit(x,equity,1); residual=equity-(slope*x+intercept); ss=sum((equity-equity.mean())**2)
    stability=dict(positive_months=sum(v>1e-12 for v in mr),negative_months=sum(v < -1e-12 for v in mr),zero_months=sum(abs(v)<=1e-12 for v in mr),positive_weeks=sum(v>1e-12 for v in wr),negative_weeks=sum(v < -1e-12 for v in wr),mean_monthly_return=avg(mr),median_monthly_return=statistics.median(mr),monthly_return_sd=statistics.pstdev(mr),monthly_downside_deviation=math.sqrt(avg([min(0,v)**2 for v in mr])),worst_month=min(mr),worst_week=min(wr),daily_expected_shortfall_5pct=avg(sorted(dr)[:max(1,math.ceil(.05*len(dr)))]),trend_slope_usd_per_day=slope,trend_residual_sd_usd=float(np.std(residual)),trend_r_squared=float(1-sum(residual**2)/ss) if ss else None,profit_per_capital_day=ret['realized_net_profit']/ret['capital_days_deployed'],risk_basis='cost-basis equity; incomplete market risk; trend descriptive only')
    dump('monthly_profit_decomposition.json',{'evidence':'L2 exploratory; outcome-filtered cohort; no recorded execution','definitions':'entry cohorts assign full later realized P&L to acquisition month; settlement cohorts use stored close proxy, not verified settlement; observed/eligible counts use decision month for both','monthly':decom})
    dump('profit_concentration_analysis.json',{'stress_portfolios':stress,'original_top_events':[{ 'event_id':i,'profit':event_profits[i]} for i in rank[:10]],'note':'Each exclusion reruns cash-constrained portfolio, removing both cost and payout. Event ranks determined post hoc on P0.'})
    dump('stability_metrics.json',stability)
    dump('side_selection_audit.json',{'counts':dict(arm_counts),'p_hat_minus_p_quantiles':dict(zip(['min','p10','median','p90','max'],map(float,np.quantile(diffs,[0,.1,.5,.9,1])))),'edge_quantiles_by_side':{s:list(map(float,np.quantile(v,[0,.1,.5,.9,1]))) for s,v in econ.items()},'limitation':'assumed complement prices, no actual A/B quotes; eligible only when a later A price and fee exist; compare original side and reconstruction only under same scenario','selection_rule':'eligibility first, then decision EV; equal ties retain A; execution checked separately'})
    dump('portfolio_risk_comparison.json',{'evidence':'L2 exploratory; assumptions and close proxies inherited; P1 open positions only unlike V4 ever-seen check','configurations':results})
    dump('portfolio_results.json',{'P0':results['P0'],'P1':results['P1'],'P2':results['P2'],'P3':results['P3']})
    for period in ('daily','weekly','monthly'):dump(period+'_returns.json',{'basis':'cost basis, UTC','periods':ret['calendar_periods'][period]})
    dump('side_specific_results.json',{'decision_counts':dict(arm_counts),'selected_sides':dict(collections.Counter(r['side'] for r in settled)),'A_results':'no actual A-side executable prices recorded; assumed-price counts only','AB_results':'identical to R0 under reconstructed historical assumptions where only B qualifies' if arm_counts['A_decision_eligible']==0 else 'see audit; historical reconstruction required','independent_evidence':None})
    print(json.dumps({'counts':dict(arm_counts),'stress':stress,'risk':{k:{z:v.get(z) for z in ('executed','realized_net_profit','max_drawdown_marked','max_same_event_committed_usd')} for k,v in results.items()},'stability':stability},indent=2))
if __name__=='__main__':main()
