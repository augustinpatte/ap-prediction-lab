"""Deterministic cash-aware allocation for simultaneously admissible signals.

This is an allocation layer, not an admission layer. It never relaxes the
model's price ceiling, spread rule or minimum quantity, never borrows and never
reuses committed cash. Remaining cash is a valid outcome.
"""
from __future__ import annotations

import math

from appl.entry_models.pricing import fee


def _finite(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def rank_candidates(candidates):
    """Rank by decision-time edge with a deterministic tie-break."""
    usable = []
    for item in candidates:
        if not isinstance(item, dict) or not item.get('accepted'):
            continue
        if not all(_finite(item.get(key)) for key in ('ask', 'ev', 'ceiling', 'earliest_exec_ts')):
            continue
        if not (0 < item['ask'] < 1) or item['ev'] <= 0 or item['ask'] > item['ceiling'] + 1e-12:
            continue
        usable.append(item)
    return sorted(usable, key=lambda item: (-item['ev'], str(item.get('market', '')),
                                            str(item.get('side', '')), str(item.get('decision_id', ''))))


def cash_aware_plan(candidates, *, cash, initial_capital, max_position_fraction=.10,
                    event_cap_fraction=.05, one_per_market=True, min_shares=5,
                    open_markets=(), event_exposure=None, depth_key='depth_under_ceiling',
                    rate_key='rate'):
    """Allocate available cash across ranked opportunities.

    The per-position cap is a fraction of initial capital, so a large cash
    balance cannot silently become an oversized single bet. The event cap is
    the existing five percent policy unless a separately registered value is
    supplied.
    """
    if not _finite(cash) or cash < 0 or not _finite(initial_capital) or initial_capital <= 0:
        raise ValueError('invalid cash or initial capital')
    if not (0 < max_position_fraction <= 1) or not (0 < event_cap_fraction <= 1):
        raise ValueError('invalid allocation fraction')
    if not isinstance(min_shares, int) or min_shares < 1:
        raise ValueError('invalid minimum shares')
    event_exposure = dict(event_exposure or {})
    open_markets = set(open_markets or ())
    per_position_cap = initial_capital * max_position_fraction
    event_cap = initial_capital * event_cap_fraction
    remaining = float(cash)
    plan, rejected = [], []
    for item in rank_candidates(candidates):
        market, event = str(item.get('market', '')), str(item.get('event_id', ''))
        if one_per_market and market in open_markets:
            rejected.append({'decision_id': item.get('decision_id'), 'reason': 'single_open_market'})
            continue
        if event_exposure.get(event, 0.) >= event_cap - 1e-9:
            rejected.append({'decision_id': item.get('decision_id'), 'reason': 'event_cap'})
            continue
        rate = item.get(rate_key, 0.)
        if not _finite(rate) or rate < 0:
            rejected.append({'decision_id': item.get('decision_id'), 'reason': 'invalid_fee_rate'})
            continue
        unit = item['ask'] + fee(item['ask'], rate)
        if not _finite(unit) or unit <= 0:
            rejected.append({'decision_id': item.get('decision_id'), 'reason': 'invalid_unit_cost'})
            continue
        depth = item.get(depth_key)
        if not _finite(depth) or depth <= 0:
            rejected.append({'decision_id': item.get('decision_id'), 'reason': 'insufficient_depth'})
            continue
        budget = min(remaining, per_position_cap, max(0., event_cap - event_exposure.get(event, 0.)))
        shares = min(float(depth), budget / unit)
        if shares < min_shares:
            rejected.append({'decision_id': item.get('decision_id'),
                             'reason': 'cash_shortage_or_insufficient_depth'})
            continue
        cost = shares * unit
        if cost > remaining + 1e-9:
            rejected.append({'decision_id': item.get('decision_id'), 'reason': 'cash_shortage'})
            continue
        remaining -= cost
        event_exposure[event] = event_exposure.get(event, 0.) + cost
        open_markets.add(market)
        plan.append({'decision_id': item.get('decision_id'), 'market': market, 'event_id': event,
                     'side': item.get('side'), 'shares': shares, 'ask': item['ask'],
                     'fee_rate': rate, 'cost': cost, 'ev': item['ev']})
    deployed = float(cash) - remaining
    return {
        'cash_before': float(cash),
        'cash_after': remaining,
        'deployed': deployed,
        'utilisation_of_cash': deployed / float(cash) if cash else None,
        'per_position_cap': per_position_cap,
        'event_cap': event_cap,
        'allocations': plan,
        'rejections': rejected,
        'event_exposure_after': event_exposure,
        'note': 'Allocation only. Admission, price ceiling, spread and depth rules are unchanged.',
    }
