"""Independent paper accounts of USD 1,000 each: one per (population, observation design, model, sizing). Balances are never
stored: they are recomputed from the journal and the verified settlement proofs.

Sizing is the function VIKE-REPLAY-1 uses (replay.open_positions), plus one limit on correlated exposure.
"""
from __future__ import annotations

from ..vike_research import economics, replay

ARMS = replay.ARMS                       # ('reference', 'TARGET50')
CAPITAL = economics.CAPITAL
GROUP_CAP = 0.10                         # of initial capital, over one correlated group (registered)


def key(population: str, design: str, model: str, arm: str) -> str:
    return f'{population}|{design}|{model}|{arm}'


def state(positions: list, proofs: dict, now_s: float) -> tuple[list, float, set]:
    """(open positions, equity, released (cid, side)): capital is free only if its resolution was final before now."""
    book = [replay.settled(p, proofs) for p in positions]
    free = [p for p in book if p['payoff'] is not None and p['available_at'] < now_s]
    released = {(p['cid'], p['side']) for p in free}
    held = [p for p in book if (p['cid'], p['side']) not in released]
    equity = CAPITAL + sum(p['shares'] * p['payoff'] - p['cost'] for p in free)
    return held, equity, released


def acquire(signal: dict, arm: str, positions: list, proofs: dict, now_s: float) -> tuple[dict | None, str | None]:
    """(the position, None) or (None, why not)."""
    held, equity, released = state(positions, proofs, now_s)
    if signal['cid'] in {p['cid'] for p in positions}:
        return None, 'market_already_held'          # one position per market and account, either side, once
    got = replay.open_positions([signal | {'status': 'fillable'}], arm, held, equity)
    if not got:
        return None, 'cash_cap_or_size'
    group = sum(p['cost'] for p in held if p['group'] == signal['group'])
    if group + got[0]['cost'] > GROUP_CAP * CAPITAL + 1e-9:
        return None, 'group_exposure_cap'
    return got[0], None
