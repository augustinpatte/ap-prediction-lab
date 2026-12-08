"""Deterministic daily request planner. Targets are ceilings for planning, not amounts to spend."""
from __future__ import annotations

import math

from .client import DAILY_LIMIT, DAILY_RESERVE

TARGETS = {'quotes': 250, 'metadata': 75, 'verification_and_settlement': 50}       # reserve: 25


def allocate(remaining: int, demand: dict) -> dict:
    """Split what the account has left today. Each purpose gets min(demand, target); spare capacity then goes to unmet demand
    in the order quotes, settlement, metadata. The reserve is never allocated."""
    unknown = set(demand) - set(TARGETS)
    if unknown:
        raise ValueError(f'unknown purpose: {sorted(unknown)}')
    free = max(0, min(remaining, DAILY_LIMIT) - DAILY_RESERVE)
    out = {}
    for purpose in ('quotes', 'verification_and_settlement', 'metadata'):
        out[purpose] = min(demand.get(purpose, 0), TARGETS[purpose], free - sum(out.values()))
    for purpose in ('quotes', 'verification_and_settlement', 'metadata'):
        out[purpose] += min(demand.get(purpose, 0) - out[purpose], free - sum(out.values()))
    return out


def quote_requests(tokens_per_instant: list, rows_per_token: int = 450, page_rows: int = 50_000) -> int:
    """Requests for one contiguous window per instant: 100 tokens a request, then extra pages for busy windows.
    rows_per_token is the planning figure for a 21-minute window (ESTIMATE from this campaign)."""
    total = 0
    for n in tokens_per_instant:
        full, rest = divmod(n, 100)
        total += sum(max(1, math.ceil(size * rows_per_token / page_rows)) for size in [100] * full + ([rest] if rest else []))
    return total
