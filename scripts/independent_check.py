"""Independent recomputation of S01-abs10000 on development.

Uses only polars and numpy on the processed files, sharing no strategy, execution or statistics code.
Run from the project folder after `research-all`: .venv/bin/python scripts/independent_check.py
"""
import glob, json, bisect
import polars as pl, numpy as np
P='data/processed/marketlens'
orders=pl.concat([pl.read_parquet(p) for p in sorted(glob.glob(P+'/orders_*.parquet'))])
obs=pl.concat([pl.read_parquet(p, columns=['market_id','t_ms','bid','ask','crossed','bid_px','bid_sz','ask_px','ask_sz']) for p in sorted(glob.glob(P+'/obs_*.parquet'))])
splits=dict(pl.read_parquet(P+'/splits.parquet').select('market_id','split').iter_rows())
clus=dict(pl.read_parquet(P+'/markets.parquet').select('market_id','cluster_id').iter_rows())
cat=dict(pl.read_parquet(P+'/markets.parquet').select('market_id','category').iter_rows())
out={r['market_id']:r for r in pl.read_parquet(P+'/outcomes_research.parquet').iter_rows(named=True)}
rates=dict(crypto=.07,sports=.05,esports=.05,weather=.05,finance=.04)
big=orders.filter(pl.col('notional')>=10000).sort(['t_ms','market_id','seq'])
books={k[0]:g.sort('t_ms',maintain_order=True) for k,g in obs.filter(pl.col('market_id').is_in(big['market_id'].unique().implode())).partition_by('market_id',as_dict=True).items()}
times={m:g['t_ms'].to_list() for m,g in books.items()}
last={}; seen={}; G=[]; N=[]
for r in big.iter_rows(named=True):
    m=r['market_id']
    pre_b,pre_a=r['pre_bid'],r['pre_ask']
    if pre_b is None or pre_a is None or r['pre_crossed']: continue
    mid=(pre_b+pre_a)/2
    if not (0.05<=mid<=0.95): continue
    d=r['side']; key=(m,d)
    if key in last and r['t_ms']-last[key]<300_000: continue
    last[key]=r['t_ms']
    if splits[m]!='development' or m not in out or out[m]['y'] is None: continue
    y=out[m]['y']
    i=bisect.bisect_left(times[m], r['t_ms']+2000)
    if i>=len(times[m]) or times[m][i]>=out[m]['resolved_ms']: continue
    b=books[m].row(i,named=True)
    bid,ask=b['bid'],b['ask']
    if bid is None or ask is None: continue
    c=clus[m]; k=seen.get(c,0); seen[c]=k+1; w=10/(10+k)
    tokmid=(bid+ask)/2 if d==1 else 1-(bid+ask)/2
    pay=y if d==1 else 1-y
    if not b['crossed']: G.append((c,w,pay-tokmid))
    if bid>=ask or ask-bid>0.10+1e-9 or times[m][i]-(r['t_ms']+2000)>300_000: continue
    ladder=list(zip(b['ask_px'],b['ask_sz'])) if d==1 else [(1-p,s) for p,s in zip(b['bid_px'],b['bid_sz'])]
    limit=(r['last_px'] if d==1 else 1-r['last_px'])+0.05
    left=25.0; sh=cost=0.0
    for p,s in ladder:
        if p>limit+1e-9 or left<=1e-12: break
        take=min(s,left/p); sh+=take; cost+=take*p; left-=take*p
    if sh<5-1e-9: continue
    fill=cost/sh
    N.append((c,w,pay-fill-rates[cat[m]]*fill*(1-fill)))
def est(v): return sum(w*x for _,w,x in v)/sum(w for _,w,_ in v), len({c for c,_,_ in v}), len(v)
print('independent S01-abs10000 dev gross (mean, clusters, n):', est(G))
print('independent S01-abs10000 dev net   (mean, clusters, n):', est(N))
c=json.load(open('experiments/results/campaign.json'))
e=next(e for e in c['experiments'] if e['experiment_id']=='S01-abs10000')['results']['development']
print('pipeline    gross', e['gross']['mean'], e['gross']['clusters']); print('pipeline    net  ', e['net']['mean'], e['net']['clusters'], e['n_filled'])

