"""Aggregate the authorized derived journal and the bounded public book sample."""
import collections
import datetime as dt
import json
import statistics
from pathlib import Path
import numpy as np
import polars as pl
from v4_em1_retrospective import ROOT, OUT, reconstruct, write

rows=[json.loads(x) for x in (ROOT/'data/derived/v3/journal_a2.jsonl').open()]
a=[r for r in reconstruct(rows) if r['y'] is not None]
events=collections.defaultdict(list); profits=collections.defaultdict(float); weeks=collections.Counter()
for r in a:
    z=r['y'] if r['side']=='A' else 1-r['y']; net=z-r['assumed_ask']-r['fee']
    events[r['event_id']].append(net/(r['assumed_ask']+r['fee']));profits[r['event_id']]+=net
    weeks[dt.datetime.fromtimestamp(r['decision_ts'],dt.timezone.utc).strftime('%G-W%V')]+=1
ranked=sorted(profits,key=profits.get,reverse=True); rng=np.random.default_rng(7)
def ci(excluded):
    means=np.array([statistics.mean(v) for k,v in events.items() if k not in excluded]); idx=rng.integers(0,len(means),size=(5000,len(means))); samples=means[idx].mean(axis=1)
    return {'estimate':float(means.mean()),'n_events':len(means),'bootstrap_95_percentile':np.quantile(samples,[.025,.975]).tolist()}
write('statistical_validation.json',{'evidence':'L2 retrospective exploratory; no selection adjustment','event_clusters':len(events),'positions':len(a),'equal_event_weight_effective_sample_size':len(events),'event_cluster_bootstrap_5000':ci(set()),'exclude_best':ci(set(ranked[:1])),'exclude_best_five':ci(set(ranked[:5])),'temporal_dependence':'cluster bootstrap assumes event independence; serial, shared-topic and related-group dependence are not estimated','calendar_weeks_with_decisions':len(weeks),'selection_adjusted_interval':None,'selection_adjusted_interval_reason':'multiplicity dependence and entire scenario family joint bootstrap not preserved; nominal interval must not be interpreted as confirmatory','power_planning_training_based':{'event_sd':.9346269787073687,'source':'reports/v3_1_quality/statistical_integrity.json training_development_sd, standard cost scenario proxy not low-cost specific','required_independent_events_for_3_percent_edge_80pct_power_two_sided_5pct':7619,'required_independent_events_for_5_percent_edge':2743,'extra_data_bytes':None,'extra_data_reason':'one public convenience sample gives no unbiased estimate of usable independent events per byte'}})
def timing_group(predicate):
    g=collections.defaultdict(list)
    for r in a:
        if predicate(r):
            z=r['y'] if r['side']=='A' else 1-r['y']
            g[r['event_id']].append((z-r['assumed_ask']-r['fee'])/(r['assumed_ask']+r['fee']))
    means=np.array([statistics.mean(v) for v in g.values()]); idx=rng.integers(0,len(means),size=(5000,len(means)))
    return {'positions':sum(len(v) for v in g.values()),'event_ids':len(g),'event_weighted_return':float(means.mean()),'bootstrap_95_percentile':np.quantile(means[idx].mean(axis=1),[.025,.975]).tolist()}
write('robustness_results.json',{'evidence':'L2 retrospective only','exclude_best_event':ci(set(ranked[:1])),'exclude_best_five_events':ci(set(ranked[:5])),'timing_more_than_300s_after_latency':sum(r['entry_grid_ts']-r['earliest_exec_ts']>300 for r in a), 'timing_at_most_300_seconds':timing_group(lambda r:r['entry_grid_ts']-r['earliest_exec_ts']<=300), 'timing_over_300_seconds':timing_group(lambda r:r['entry_grid_ts']-r['earliest_exec_ts']>300), 'timing_interpretation':'post hoc analysis of consumed A2 journal; groups can share event IDs, no recorded depth; not independent, no causal latency conclusion','adverse_fees_latency_and_depth':'no independent recorded-book evaluation; no basis to estimate depth sensitivity','single_market_portfolios':'see portfolio_results.json; exploratory repeated-use data, not a second test'})
x=pl.read_parquet(ROOT/'data/v4_em1/vike_book_events.parquet'); m=json.loads((ROOT/'data/v4_em1/vike_metadata.json').read_text())[0]; end=dt.datetime.fromisoformat(m['endDate'].replace('Z','+00:00')).timestamp(); books=x.filter((pl.col('event_type')=='book') & (pl.col('local_ts') < int(end*1000))); vals=[]; bad=0
for r in books.iter_rows(named=True):
    try:
        bids=[(float(p),float(q)) for p,q in json.loads(r['bids']) if float(q)>0];asks=[(float(p),float(q)) for p,q in json.loads(r['asks']) if float(q)>0]
    except (ValueError, TypeError):
        bad+=1;continue
    if not bids or not asks: bad+=1;continue
    b=max(p for p,q in bids);ask=min(p for p,q in asks)
    if b>=ask:bad+=1;continue
    vals.append(((ask-b)/2,sum(q for p,q in asks if p<=ask+.01+1e-9)))
old={r['market_id'] for r in rows}; dev={json.loads(s)['market_id'] for s in (ROOT/'data/derived/v3/journal_development_validation.jsonl').open()};cid=x['condition_id'][0]
quality={'source':'Vike no-key sample; https://vike.io/data/polymarket/historical-data; personal use terms','sample_bytes':(ROOT/'data/v4_em1/vike_book_events.parquet').stat().st_size,'rows':x.height,'condition_count':x['condition_id'].n_unique(),'token_count':x['token_id'].n_unique(),'event_types':dict(collections.Counter(x['event_type'].to_list())),'status_counts':dict(collections.Counter(x['status'].to_list())),'local_receipt_min_utc':dt.datetime.fromtimestamp(x['local_ts'].min()/1000,dt.timezone.utc).isoformat(),'local_receipt_max_utc':dt.datetime.fromtimestamp(x['local_ts'].max()/1000,dt.timezone.utc).isoformat(),'market_scheduled_end_utc':m['endDate'],'one_hour_decision_utc':dt.datetime.fromtimestamp(end-3600,dt.timezone.utc).isoformat(),'first_record_after_one_hour_decision_seconds':x['local_ts'].min()/1000-(end-3600),'pre_scheduled_end_book_snapshots':books.height,'pre_end_malformed_one_sided_or_crossed':bad,'pre_end_valid_two_sided':len(vals),'pre_end_median_half_spread':statistics.median(v[0] for v in vals) if vals else None,'pre_end_fraction_half_spread_le_one_cent':sum(v[0]<=.0100000001 for v in vals)/len(vals) if vals else None,'pre_end_median_ask_depth_within_one_cent_shares':statistics.median(v[1] for v in vals) if vals else None,'usable_em1_decisions':0,'reason':'all seven scheduled decision horizons precede start of sample; no causal decision book or original reference price; no trades inferred','observed_gaps_caveat':'status markers count recorder interruptions, not independent missing observations; snapshots are serially correlated'}
write('data_quality.json',quality)
write('independence_audit.json',{'chronology':'sample timestamp is after 2026-10-01 training cutoff and after V2 final window; none of its data covers a model decision','condition_id_matches_a2_journal':cid in old,'condition_id_matches_dev_validation_journal':cid in dev,'token_id_overlap':'not established for all prior experiments','event_id_overlap':'not established','related_event_group_overlap':'not established','decision_timestamp_overlap':'no model decision exists in sample','holdout':'V2 final not opened; sample cannot be promoted to independent evaluation without complete overlap audit'})
print(json.dumps(quality,indent=2))
