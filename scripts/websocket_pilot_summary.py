"""Remove local paths and summarize recorded public collector comparisons."""
import json
from pathlib import Path
from collections import Counter
from appl.config import Config
from appl.ingestion.storage import write_json_atomic

cfg = Config()
p = cfg.path('reports', 'data_completion', 'websocket_live_pilot.json')
r = json.loads(p.read_text())
path = Path(r.pop('output_file'))
r.pop('checkpoint_file', None)
counts = Counter()
comparisons = []
with path.open() as f:
    for line in f:
        row = json.loads(line)
        if 'rest_reconciliation' in row:
            comparisons.append(row['rest_reconciliation'])
        elif row.get('event_type'):
            counts[row['event_type']] += 1
r['event_types'] = dict(counts)
r['depth_discrepancies'] = {'comparisons': len(comparisons), 'disagreements': sum(not c['agrees'] for c in comparisons),
                            'differing_bid_levels': sum(c['bid_levels_differ'] for c in comparisons),
                            'differing_ask_levels': sum(c['ask_levels_differ'] for c in comparisons),
                            'comparison_is_atomic': False}
r['capture'] = 'data/market_ws/' + path.name
r['gap_limitation'] = 'No documented sequence numbers; only indirect anomalies and reconnections are observable.'
write_json_atomic(p, r)
print(json.dumps(r, indent=2))
