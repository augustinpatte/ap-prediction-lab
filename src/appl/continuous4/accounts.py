"""Independent USD 1,000 paper accounts, recomputable from the journals and the settlement proofs alone.

The sizing and the exposure limits are the campaign's (vike_research.replay.open_positions): reference = 1% of initial capital a
position and 5% an event; TARGET50 = 5% of equity a position and an event, at most 50% committed. Capital returns only once a
resolution is verified and was final before the decision that would reuse it.
"""
from __future__ import annotations

import collections

import numpy as np

from ..vike_research import economics, replay
from . import ACCOUNTS, ARMS, SAMPLES

KEEP = ('cid', 'side', 'token', 'event_id', 't', 'category', 'rate', 'price', 'fee', 'shares', 'cost', 'decision_ask', 'decision_spread',
        'size', 'p_model_side', 'se', 'p_mid_side', 'consensus', 'u', 'family', 'city')
STRESS = {'registered_fees': (1.0, 0.0), 'fees_x2': (2.0, 0.0), 'fees_x5': (economics.FEE_STRESS[0], 0.0),
          'price_plus_1c': (1.0, 0.01), 'price_plus_2c': (1.0, 0.02), 'price_plus_5c': (1.0, 0.05),
          'fees_x2_and_price_plus_2c': (2.0, 0.02)}


def keys() -> list[str]:
    return [f'{s}|{m}|{a}|{x}' for s, ms in ACCOUNTS.items() for m in ms for a in ARMS for x in SAMPLES]


def positions_of(records: list) -> dict:
    out: dict = {k: [] for k in keys()}
    for record in records:
        for key, opened in record.get('positions', {}).items():
            out[key] += opened
    return out


def allocate(found: dict, earlier: dict, proof: dict, t: int, in_matched: set) -> dict:
    """found: 'study|model' -> signals of instant t. Returns the positions opened now, per account."""
    out = {}
    for name, sigs in found.items():
        for sample in SAMPLES:
            mine = sigs if sample == 'full' else [s for s in sigs if s['cid'] in in_matched]
            for arm in ARMS:
                key = f'{name}|{arm}|{sample}'
                book = [replay.settled(p, proof) for p in earlier[key]]
                free = [p for p in book if p['payoff'] is not None and p['available_at'] < t]
                released = {(p['cid'], p['side']) for p in free}
                held = [p for p in book if (p['cid'], p['side']) not in released]
                equity = economics.CAPITAL + sum(p['shares'] * p['payoff'] - p['cost'] for p in free)
                opened = replay.open_positions(mine, arm, held, equity, released)
                out[key] = [{k: p.get(k) for k in KEEP} for p in opened]
    return out


def pnl(p: dict, fee_mult: float = 1.0, worse: float = 0.0) -> tuple[float, float]:
    """(net, cost) of one settled position with the same shares under another fee or price."""
    price = min(p['price'] + worse, 0.999)
    cost = p['shares'] * (price + p['rate'] * fee_mult * price * (1 - price))
    return p['shares'] * p['payoff'] - cost, cost


def account(positions: list, proof: dict, start: float, now: float) -> dict:
    """Settled money, exposure and risk of one account. Unsettled positions are counted and left out of every P&L figure."""
    book = [replay.settled(p, proof) for p in positions]
    done = [p for p in book if p['payoff'] is not None]
    out = {'positions': len(book), 'settled': len(done), 'pending': len(book) - len(done),
           'events': len({p['event_id'] for p in book}), 'decision_dates': len({p['t'] for p in book}),
           'deployed_usd': float(sum(p['cost'] for p in book)), 'open_cost_usd': float(sum(p['cost'] for p in book if p['payoff'] is None))}
    net = sum(p['shares'] * p['payoff'] - p['cost'] for p in done)
    cost = sum(p['cost'] for p in done)
    out |= {'net_pnl_usd': float(net), 'settled_cost_usd': float(cost), 'fees_usd': float(sum(p['shares'] * p['fee'] for p in done)),
            'return_per_dollar': float(net / cost) if cost else None, 'return_on_initial_capital': float(net / economics.CAPITAL)}
    expected = [(p['shares'] * p['p_model_side'] - p['cost'], p['cost']) for p in done if p.get('p_model_side') is not None]
    out['expected_return_per_dollar'] = float(sum(a for a, _ in expected) / sum(b for _, b in expected)) if expected else None
    out['win_rate'] = float(np.mean([p['payoff'] for p in done])) if done else None
    out['break_even_win_rate'] = float(cost / sum(p['shares'] for p in done)) if done else None
    out['stress_net_usd'] = {name: float(sum(pnl(p, *s)[0] for p in done)) for name, s in STRESS.items()}
    # realised equity (positions are held at cost until a verified resolution: no mark to market)
    steps = collections.defaultdict(float)
    for p in done:
        steps[p['available_at']] += p['shares'] * p['payoff'] - p['cost']
    equity = np.cumsum([economics.CAPITAL] + [steps[k] for k in sorted(steps)])
    peak = np.maximum.accumulate(equity)
    out['max_drawdown'] = float(np.max((peak - equity) / peak))
    out['equity_usd'] = float(equity[-1])
    area = sum(p['cost'] * max(0.0, (p['available_at'] if p['payoff'] is not None else now) - p['t']) for p in book)
    out['capital_utilization'] = float(area / (economics.CAPITAL * (now - start))) if now > start else 0.0
    return out
