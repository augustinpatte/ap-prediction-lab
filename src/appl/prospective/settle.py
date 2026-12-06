"""Settlement of prospective positions through the EXISTING verified-proof pipeline (appl.multi_strategy.settlement).

Evidence is the finalized on-chain ConditionResolution log plus its receipt; the provider block hint only says where to look.
Proofs are cached append-only (ProofCache) so a restart or a second strategy never re-fetches one. Only conditions that hold an
open position and whose scheduled end has passed are asked about, in end-date order. `permit` is the provider quota gate.
"""
from __future__ import annotations

import json

from appl.multi_strategy import settlement as S


def open_conditions(engines, now: float):
    """(order, tokens_of): conditions with an unsettled position in any engine and a scheduled end at or before `now`."""
    ends, tokens = {}, {}
    for e in engines.engines.values():
        for r in e.db.execute('SELECT DISTINCT market FROM positions WHERE settled=0'):
            meta = json.loads(e.db.execute('SELECT metadata FROM markets WHERE id=?', (r[0],)).fetchone()[0])
            if float(meta['end']) <= now:
                ends[r[0]] = float(meta['end'])
                tokens[r[0]] = meta['tokens']
    return sorted(ends, key=lambda c: (ends[c], c)), tokens


def settle(engines, cache: S.ProofCache, *, vike_get, rpc, latest_block, permit, now, reserve=25):
    order, tokens_of = open_conditions(engines, now)
    if not order:
        return {'conditions_considered': 0, 'verified': 0, 'applied': 0, 'stopped': None}
    rep = S.settle_conditions(order, tokens_of, cache, list(engines.engines.values()), vike_get=vike_get, rpc=rpc, latest_block=latest_block,
                              permit=permit, reserve=reserve, retry_pending=True, now=now)
    return {'conditions_considered': len(order)} | rep
