"""Outcome-blind market universe shared by the EM1 pilot driver and the multi-strategy runner.

Joins archive tokens, Vike market metadata (end date, token ids, neg_risk, slug) and the exclusion rules of the
registration. Reads no price, no resolution status and no outcome. Every drop is counted and listed.
"""
from __future__ import annotations

import json
from pathlib import Path

from appl.em1_paper.settlement import USDC_E, binary_position_id


def build_markets(data, archive_dir):
    """Returns (markets, exclusions). `data` has condition_id, token_id and category columns."""
    ARCHIVE = Path(archive_dir)
    lookup = {}
    path = ARCHIVE / '_market_lookup.jsonl'
    for line in path.read_text().splitlines() if path.exists() else []:
        row = json.loads(line)
        lookup[row['condition_id'].lower()] = row
    prior = json.loads((ARCHIVE / '_prior_ids.json').read_text())
    prior_c, prior_t = set(prior['conditions']), set(prior['tokens'])
    cat_of = {r['condition_id'].lower(): r['category'] for r in data.select('condition_id', 'category').unique().to_dicts()}
    tokens_of = {}
    for r in data.select('condition_id', 'token_id').unique().to_dicts():
        tokens_of.setdefault(r['condition_id'].lower(), set()).add(r['token_id'])
    markets, excluded = [], {}
    def drop(cid, why):
        excluded.setdefault(why, []).append(cid)
    for cid, category in sorted(cat_of.items()):
        row = lookup.get(cid)
        if row is None:
            drop(cid, 'not_looked_up_quota'); continue
        if row.get('unknown'):
            drop(cid, 'unknown_to_vike'); continue
        if cid in prior_c or tokens_of[cid] & prior_t:
            drop(cid, 'previously_studied'); continue
        if row.get('neg_risk') != 0:
            drop(cid, 'neg_risk_or_unknown_unsupported_settlement'); continue
        vt = [str(t) for t in row['token_ids']]
        derived = [binary_position_id(cid, i, USDC_E) for i in (1, 2)]
        if vt != derived or set(vt) != tokens_of[cid]:
            drop(cid, 'token_mapping_unverified'); continue
        slug = row.get('slug') or cid
        markets.append({'id': cid, 'event_id': 'fam:' + '-'.join(slug.split('-')[:4]), 'condition_cluster': cid,
                        'end': row['end_date'] / 1000., 'category': category, 'tokens': vt,
                        'outcomes': ['outcome_0', 'outcome_1'], 'slug': slug,
                        'end_source': 'vike /markets/{condition_id} end_date, retrieved after the event'})
    return markets, excluded
