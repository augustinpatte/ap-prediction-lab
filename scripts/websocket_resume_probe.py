"""Resume the completed public capture briefly to exercise its persisted checkpoint."""
import asyncio
import json
from appl.config import Config
from appl.ingestion.ws import collect
from appl.ingestion.storage import write_json_atomic

cfg = Config()
report = json.loads(cfg.path('reports', 'data_completion', 'websocket_live_pilot.json').read_text())
path = cfg.path(report['capture'])
checkpoint = json.loads(path.with_suffix('.checkpoint.json').read_text())
result = asyncio.run(collect(cfg, checkpoint['assets'], .1, 1_000_000, resume=str(path)))
result.pop('output_file', None)
result.pop('checkpoint_file', None)
write_json_atomic(cfg.path('reports', 'data_completion', 'websocket_resume_probe.json'), result)
print(json.dumps(result, indent=2))
