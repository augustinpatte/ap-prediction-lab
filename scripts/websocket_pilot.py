"""Ten-minute public market recorder with bounded, ledgered market discovery."""
import asyncio
import json
from appl.config import Config
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger, write_json_atomic
from appl.ingestion.ws import collect

cfg = Config()
ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
client = ReadOnlyClient(requests_per_second=2, max_retries=0, max_download_bytes=min(500_000, ledger.remaining(cfg.budgets.max_download_gb)))
result = {'live_verified': False}
try:
    markets = client.get_json('https://gamma-api.polymarket.com/markets', {'active': 'true', 'closed': 'false', 'limit': 10})
    for market in markets:
        tokens = market.get('clobTokenIds') or []
        tokens = json.loads(tokens) if isinstance(tokens, str) else tokens
        if market.get('acceptingOrders') and len(tokens) >= 2 and all(str(t).isdecimal() for t in tokens[:2]):
            break
    else:
        raise RuntimeError('no active accepting market with two token IDs returned')
    ledger.add('websocket pilot market discovery', client.bytes_downloaded, 'public Gamma metadata')
    client.close()
    result = asyncio.run(collect(cfg, [str(t) for t in tokens[:2]], 10, 10_000_000))
    result['live_verified'] = result['events'] > 0 and result['rest_comparisons'] > 0
except Exception as exc:
    result['error'] = type(exc).__name__ + ': ' + str(exc)[:300]
    if client.bytes_downloaded and not any(e.get('label') == 'websocket pilot market discovery' and e.get('bytes') == client.bytes_downloaded for e in ledger.entries[-1:]):
        ledger.add('websocket pilot market discovery', client.bytes_downloaded, 'public Gamma metadata')
    client.close()
write_json_atomic(cfg.path('reports', 'data_completion', 'websocket_live_pilot.json'), result)
print(json.dumps(result, indent=2))
