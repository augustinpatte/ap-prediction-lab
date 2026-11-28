"""Aggregate accounting diagnostics over the five locally acquired pilot histories."""
import glob
import json
import numpy as np
from appl.config import Config
from appl.v31 import wallet_quality as Q
from appl.v31 import wallet_metrics as M
from appl.ingestion.storage import write_json_atomic

cfg = Config()
files = glob.glob(str(cfg.path('data', 'raw', 'wallet_history_pilot', '*.json.gz')))
original = Q.glob.glob
try:
    Q.glob.glob = lambda pattern: files
    rows = Q.wallet_rows(cfg)
finally:
    Q.glob.glob = original
comparable = [w for w in rows if w['n_inwin'] > 0]
out = {'wallets': len(rows), 'comparable_wallets': len(comparable), 'complete_histories': sum(w['complete'] for w in rows),
       'wallets_with_unobserved_inventory': sum(w['short_beyond'] > 1e-6 for w in rows),
       'wallets_with_split_merge_or_conversion': sum(w['split_merge'] for w in rows),
       'matched_positions': sum(w['n_inwin'] for w in rows),
       'wallet_error': M.error_metrics([w['rep_wallet'] for w in comparable], [w['api_wallet'] for w in comparable]) if comparable else None,
       'inferred_losers_zero_wallet_error': M.error_metrics([w['rep_wallet_b'] for w in comparable], [w['api_wallet'] for w in comparable]) if comparable else None,
       'note': 'Truncated histories; inferred-zero variant is diagnostic only and does not establish settlement or causation.'}
write_json_atomic(cfg.path('reports', 'data_completion', 'wallet_pilot_accounting.json'), out)
print(json.dumps(out, indent=2))
