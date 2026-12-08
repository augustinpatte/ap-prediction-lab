"""The only reader of the sealed VIKE-EXP-1 outcomes. Used by evaluation and by walk-forward training, never by sampling.

Refuses to open until the decision journal (predictions and acceptances that need no outcome) exists on disk.
"""
from __future__ import annotations

import json

import polars as pl

from ..config import Config

SEALED = 'data/vike_expanded/sealed_outcomes.jsonl'
JOURNAL = 'experiments/manifests/vike_expanded_journal.json'


class JournalMissing(PermissionError):
    pass


def load(cfg: Config) -> pl.DataFrame:
    """(cid, y, resolved_ts, resolved_block). y = 1 when the FIRST token won. Anything but a one-hot payout is dropped."""
    if not cfg.path(*JOURNAL.split('/')).exists():
        raise JournalMissing('freeze the decision journal before reading any outcome')
    rows = {}
    for line in cfg.path(*SEALED.split('/')).read_text().splitlines():
        if line.strip():
            r = json.loads(line)
            pay, tokens = r.get('payouts'), r.get('token_ids')
            if not (pay and tokens and len(pay) == 2 and sorted(float(v) / sum(pay) for v in pay) == [0.0, 1.0]):
                continue
            rows[r['condition_id']] = {'cid_lower': r['condition_id'], 'y': 1.0 if pay[0] > 0 else 0.0, 'first_token': str(tokens[0]),
                                       'resolved_ts': r['resolved_ts_ms'] / 1000.0, 'resolved_block': r['resolved_block']}
    return pl.DataFrame(list(rows.values()), infer_schema_length=None)
