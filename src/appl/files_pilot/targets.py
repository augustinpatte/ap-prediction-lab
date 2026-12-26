"""The markets of the pilot: those an earlier study had already read on the same date (registration, `selection_of_markets`).

Only identity columns are read (and, for the cross-source check, the recorded bid and ask). No outcome column is ever named.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

import polars as pl

from . import MAIN

STUDY_CATEGORY = {'weather': 'weather', 'culture': 'pop-culture'}


def instant(date: str) -> int:
    return int(datetime.fromisoformat(f'{date}T14:00:00').replace(tzinfo=timezone.utc).timestamp())


def order(markets: list[dict]) -> list[int]:
    return sorted(range(len(markets)), key=lambda i: hashlib.sha256(f'CONTINUOUS-5|{markets[i]["condition_id"]}'.encode()).hexdigest())


def load(date: str, category: str, root=MAIN) -> list[dict]:
    if date == '2026-11-16':
        doc = json.loads((root / 'data/multi_strategy2/candidate_manifest.json').read_text())
        rows = [{'condition_id': m['id'], 'tokens': [str(t) for t in m['tokens']]} for m in doc['markets']
                if m['category'] == category and len(m['tokens']) == 2]
    else:
        rows = [{'condition_id': r['cid'], 'tokens': [str(r['token_a']), str(r['token_b'])]} for r in _vike_exp(date, root)
                if STUDY_CATEGORY.get(r['study']) == category]
    return sorted({r['condition_id']: r for r in rows}.values(), key=lambda r: r['condition_id'])


def _vike_exp(date: str, root) -> list[dict]:
    return (pl.scan_parquet(root / 'data/vike_expanded/decisions.parquet').filter(pl.col('t') == instant(date))
            .select('study', 'cid', 'token_a', 'token_b', 'bid', 'ask').collect().to_dicts())


def rest_quotes(date: str, root=MAIN) -> dict:
    """condition id -> (bid, ask) that VIKE-EXP-1 obtained from the REST route at 14:00 UTC, where it had a quote."""
    if date == '2026-11-16':
        return {}
    return {r['cid']: (r['bid'], r['ask']) for r in _vike_exp(date, root) if r['bid'] is not None and r['ask'] is not None}
