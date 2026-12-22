"""What one polling sweep asks for, under a request allowance. Deterministic.

Priority: markets whose model window is open or opens before the next sweep (their tokens cannot wait), then the others, the
longest unpolled first. Tokens beyond the allowance are reported as not polled, never silently dropped.
"""
from __future__ import annotations

import hashlib

from . import windows

TOKENS = 100


def plan(markets: dict, last_polled: dict, now_s: float, sweep_s: float, max_requests: int) -> dict:
    urgent, rest = [], []
    for cid in sorted(markets):
        m = markets[cid]
        (urgent if windows.opens_within(m['end_ts'], now_s, sweep_s) else rest).append(cid)
    order = lambda cid: (last_polled.get(cid, 0), hashlib.sha256(f'{int(now_s // sweep_s)}:{cid}'.encode()).hexdigest())
    ranked = sorted(urgent, key=order) + sorted(rest, key=order)
    tokens = [t for cid in ranked for t in markets[cid]['tokens']]
    batches = [tokens[i:i + TOKENS] for i in range(0, len(tokens), TOKENS)]
    taken = batches[:max(0, max_requests)]
    covered = sum(len(b) for b in taken) // 2
    return {'batches': taken, 'markets_polled': ranked[:covered], 'markets_not_polled': len(ranked) - covered,
            'urgent_not_polled': max(0, len(urgent) - covered)}
