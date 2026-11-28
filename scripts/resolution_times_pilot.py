"""Fetch a bounded timing-only sample; never open protected outcomes."""
import json
from appl.config import Config
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.outcome_availability import acquire
from appl.ingestion.storage import write_json_atomic

cfg = Config()
client = ReadOnlyClient(requests_per_second=3, max_retries=0, max_download_bytes=1_000_000)
try:
    result = acquire(cfg, client, max_requests=20, max_bytes=1_000_000)
finally:
    client.close()
write_json_atomic(cfg.path('reports', 'data_completion', 'resolution_times_pilot.json'), result)
print(json.dumps(result, indent=2))
