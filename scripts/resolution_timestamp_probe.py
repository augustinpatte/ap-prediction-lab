"""Inspect the timestamp representation of one research-resolution response."""
import json
import polars as pl
from appl.config import Config
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.storage import DownloadLedger, write_json_atomic

cfg = Config()
sidecar = cfg.path('data', 'processed', 'priceset', 'outcome_availability.parquet')
cid = pl.read_parquet(sidecar).filter(pl.col('outcome_known_ts').is_null())['cid'][0]
client = ReadOnlyClient(max_retries=0, max_download_bytes=100_000)
try:
    rows = client.get_json('https://data-api.polymarket.com/v2/resolutions', {'condition': cid}).get('data', [])
    values = [r.get('resolved_at') for r in rows]
    result = {'records': len(rows), 'resolved_at_types': [type(v).__name__ for v in values],
              'resolved_at_present': [v is not None for v in values], 'resolved_at_values': values,
              'bytes': client.bytes_downloaded}
finally:
    DownloadLedger(cfg.path('data', 'download_ledger.json')).add('resolution timestamp format probe', client.bytes_downloaded)
    client.close()
write_json_atomic(cfg.path('reports', 'data_completion', 'resolution_timestamp_probe.json'), result)
print(json.dumps(result, indent=2))
