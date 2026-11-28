"""Foreground diagnostic recorder, not an autonomous strategy or a profitability test."""
import argparse
import asyncio
import hashlib
import json
from pathlib import Path
from appl.config import Config
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger, write_json_atomic
from appl.ingestion.ws import collect

parser=argparse.ArgumentParser()
parser.add_argument('--minutes',type=float,default=15)
parser.add_argument('--markets',type=int,default=5,choices=range(1,21))
args=parser.parse_args()
cfg=Config(); ledger=DownloadLedger(cfg.path('data','download_ledger.json'))
client=ReadOnlyClient(requests_per_second=2,max_retries=0,max_download_bytes=min(2_000_000,ledger.remaining(cfg.budgets.max_download_gb)))
try:
    markets=client.get_json('https://gamma-api.polymarket.com/markets',{'active':'true','closed':'false','limit':100})
finally:
    ledger.add('v4 diagnostic market discovery',client.bytes_downloaded,'public Gamma response body');client.close()
def tokens(m):
    value=m.get('clobTokenIds') or []
    try: value=json.loads(value) if isinstance(value,str) else value
    except ValueError: return []
    return [str(x) for x in value] if len(value)==2 and all(str(x).isdecimal() for x in value) else []
eligible=[m for m in markets if m.get('acceptingOrders') and len(tokens(m))==2]
eligible.sort(key=lambda m:hashlib.sha256(('v4-em1-pilot:'+str(m.get('conditionId'))).encode()).digest())
selected=eligible[:args.markets]
if not selected: raise RuntimeError('no eligible active binary market in public listing')
local=cfg.path('data','v4_em1','pilot_universe.json'); write_json_atomic(local,{'scope':'diagnostic, not frozen evaluation universe','markets':selected})
assets=[t for m in selected for t in tokens(m)]
result=asyncio.run(collect(cfg,assets,args.minutes,40_000_000));result.update(markets=len(selected),assets=len(assets),requested_minutes=args.minutes,scope='diagnostic only; no strategy decisions or profitability evaluation')
result.pop('output_file', None); result.pop('checkpoint_file', None)  # raw paths remain local
write_json_atomic(cfg.path('reports','v4_em1','live_pilot.json'),result)
print(json.dumps(result,indent=2))
