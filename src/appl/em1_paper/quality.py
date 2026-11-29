"""Aggregate persisted observation quality without exposing raw market payloads."""
from collections import Counter
import json


def summarize_quality(db, decisions, executions):
    errors=Counter();spreads=[];pair_skews=[];latest=None;total=0;valid=0
    for row in db.execute('SELECT received,payload FROM observations'):
        total+=1;payload=json.loads(row['payload']);latest=max(latest or row['received'],row['received'])
        if payload.get('wall_skew_seconds') is not None:
            pair_skews.append(payload['wall_skew_seconds'])
        book=payload.get('book')
        if book:
            valid+=1
            try: spreads.append(min(float(p) for p,_ in book['asks'])-max(float(p) for p,_ in book['bids']))
            except (KeyError,TypeError,ValueError): errors['invalid_persisted_book']+=1
        elif payload.get('error'): errors[str(payload['error']).split(':')[0]]+=1
    elig=Counter()
    for d in decisions:
        for c in d.get('candidates',[]):
            if c.get('eligible') and c.get('spread_eligible',True): elig[c['side']]+=1
    delays=[];processing_delays=[]
    for e in executions:
        if e.get('observation_id') is not None and e.get('execution_observed_ts') is not None and e.get('earliest_exec_ts') is not None:
            delays.append(e['execution_observed_ts']-e['earliest_exec_ts'])
        if e.get('execution_processed_at') is not None and e.get('earliest_exec_ts') is not None:
            processing_delays.append(e['execution_processed_at']-e['earliest_exec_ts'])
    return {'observations':total,'valid_books':valid,'latest_observation':latest,'errors':dict(errors),
            'spreads':spreads,'pair_wall_skews_seconds':pair_skews,'side_eligibility':dict(elig),'execution_delays_seconds':delays,
            'execution_processing_delays_seconds':processing_delays}
