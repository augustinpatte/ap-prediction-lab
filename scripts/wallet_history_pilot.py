"""Bounded independent five-wallet reacquisition; output aggregates only."""
import gzip
import json
from appl.config import Config
from appl.ingestion import wallet_b2 as B
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger, check_budget, write_json_atomic
from appl.v31 import wallet_metrics as M

cfg = Config()
ledger = DownloadLedger(cfg.path('data', 'download_ledger.json'))
limit = min(80_000_000, ledger.remaining(cfg.budgets.max_download_gb))
check_budget(cfg.path('data'), cfg.budgets.max_storage_gb, extra_bytes=limit)
client = ReadOnlyClient(requests_per_second=3, max_retries=0, max_download_bytes=limit)
report = cfg.path('reports', 'data_completion', 'wallet_pilot.json')
out = json.loads(report.read_text()) if report.exists() else {'selection': 'first five deterministic hash-ranked eligible wallets; independent of profitability', 'requested': 5, 'wallets_completed': 0, 'complete_histories': 0, 'endpoints': {}}
out['error'] = None
try:
    for wallet in B.wallet_cohort(cfg, 5):
        dest = cfg.path('data', 'raw', 'wallet_history_pilot')
        if (dest / (wallet + '.json.gz')).exists():
            continue
        doc = {'wallet': wallet, 'truncated': {}}
        endpoint_stats = {}
        specs = [('trades_all', '/v2/trades', {'user': wallet, 'start': 1, 'taker_only': 'false'}, B.TRADE_KEEP), ('trades_taker', '/v2/trades', {'user': wallet, 'start': 1, 'taker_only': 'true'}, B.TRADE_KEEP), ('positions_closed', '/v2/positions', {'user': wallet, 'status': 'CLOSED', 'sort_by': 'TIMESTAMP'}, B.POS_KEEP), ('activity', '/v2/activity', {'user': wallet, 'type': B.NON_TRADE, 'start': 1}, B.ACT_KEEP)]
        for name, path, params, keep in specs:
            rows, truncated = B.paged(client, path, params, 5, keep)
            doc[name] = rows
            doc['truncated']['positions' if name == 'positions_closed' else name] = truncated
            endpoint_stats[name] = {'rows': len(rows), 'incomplete': int(truncated)}
        dest.mkdir(parents=True, exist_ok=True)
        with gzip.open(dest / (wallet + '.json.gz'), 'wt') as f:
            json.dump(doc, f)
        for name, counts in endpoint_stats.items():
            stat = out['endpoints'].setdefault(name, {'rows': 0, 'incomplete': 0})
            stat['rows'] += counts['rows']
            stat['incomplete'] += counts['incomplete']
        out['wallets_completed'] += 1
        out['complete_histories'] += int(M.history_coverage(doc, None)['history_complete'])
except Exception as exc:
    out['error'] = type(exc).__name__ + ': ' + str(exc).split('?')[0][:240]
finally:
    if 'http' in out:
        out.setdefault('runs', []).append(out['http'])
    out.setdefault('runs', []).append(client.stats())
    out.pop('http', None)
    ledger.add('five wallet history pilot', client.bytes_downloaded, 'public API; five-page cap per endpoint')
    client.close()
    write_json_atomic(cfg.path('reports', 'data_completion', 'wallet_pilot.json'), out)
print(json.dumps(out, indent=2))
