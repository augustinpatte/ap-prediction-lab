"""Data availability and the trade-price / midpoint mismatch, measured on the campaign's already recorded windows of instants
BEFORE the registration. HISTORICAL CONTEXT: none of this is a prospective observation. No outcome is read, no request is made."""
from __future__ import annotations

import json

import numpy as np
import polars as pl

from ..vike_research import models
from . import REPORTS, gates
from .campaign import Campaign, quote_frame, verify_against_journal


def run(campaign: Campaign | None = None) -> dict:
    campaign = campaign or Campaign()
    first = int(gates.registration()['first_instant_ts'])
    rows, instants = [], []
    for record in campaign.journals():
        if record['verdict'] != 'replay' or record['instant'] >= first:
            continue
        t = record['instant']
        snapshot, _ = campaign.universe(t)
        tokens = {r[k] for r in snapshot['rows'] for k in ('token_a', 'token_b')}
        events, complete, _ = campaign.events(t, tokens)
        frame = quote_frame(snapshot['rows'], t, events, complete)
        verify_against_journal(frame, record['rows'])          # the reader reproduces the campaign exactly, or this stops
        last = {}
        for r in snapshot['rows']:
            trades = [(int(e['local_ts']), float(e['price']) if side == 'token_a' else 1 - float(e['price']))      # second token mirrored
                      for side in ('token_a', 'token_b') for e in events.get(r[side], [])
                      if e['event_type'] == 'trade' and int(e['local_ts']) <= t * 1000]
            if trades:
                last[r['cid']] = max(trades)[1]
        instants.append(record['date'])
        rows += [r | {'p_trade': last.get(r['cid']), 'study_': r['study']} for r in frame.to_dicts()]
    d = pl.DataFrame(rows, infer_schema_length=None)
    out = {'label': 'HISTORICAL CONTEXT, before registration; not prospective observations', 'instants': instants,
           'campaign_journal_reproduced_exactly': True, 'studies': {}}
    for study in ('weather', 'culture'):
        part = d.filter(pl.col('study_') == study)
        scored = part.filter(models.scored(part))
        spread = (scored['ask'] - scored['bid']).to_numpy()
        traded = scored.filter(pl.col('p_trade').is_not_null())
        gap = np.abs((traded['p'] - traded['p_trade']).to_numpy())
        depth = scored['x_ask_size'].drop_nulls().to_numpy()
        out['studies'][study] = {
            'rows': part.height, 'two_sided_book_at_instant': int(part['p'].count()), 'scored': scored.height,
            'median_spread': float(np.median(spread)), 'p90_spread': float(np.quantile(spread, 0.9)),
            'with_execution_book': int(scored['x_ts'].count()), 'median_top_ask_shares': float(np.median(depth)),
            'consensus_90_99': int(scored.filter((pl.max_horizontal('p', 1 - pl.col('p')) >= 0.9)
                                                 & (pl.max_horizontal('p', 1 - pl.col('p')) <= 0.99)).height),
            'with_a_trade_in_the_10_minutes_before': traded.height,
            'midpoint_minus_last_trade': None if not gap.size else {
                'median': float(np.median(gap)), 'p90': float(np.quantile(gap, 0.9)), 'share_over_1c': float(np.mean(gap > 0.01)),
                'share_over_2c': float(np.mean(gap > 0.02))}}
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / 'data_audit.json').write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    return out
