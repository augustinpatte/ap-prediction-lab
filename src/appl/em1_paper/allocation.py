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


# ---------------------------------------------------------------------------------------------------------------------
# TARGET50: dynamic position sizing toward a utilisation objective. Pure arithmetic, called by the shared execution
# engine (appl.em1_paper.engine.Engine._attempt_locked) at the moment an acquisition is attempted, so it can only use
# state that exists at that moment. It is an ALLOCATION layer: it never changes admission, ceiling, spread or depth rules.
#
# Conventions (owner brief, registered in config/amendment_multi_strategy_A1_target50.yaml before any outcome access):
#   equity            cost-basis accounting equity = available cash + acquisition cost of positions not yet settled.
#                     Payouts are included only after the engine has released them to cash (unavailable or future
#                     settlement proceeds are never counted). Marked and liquidation values are not used for sizing.
#   committed         acquisition cost (fees included) of positions not yet settled.
#   target            target_fraction * equity; remaining target = max(0, target - committed).
#   position cap      position_fraction * equity, applied to the acquisition cost of one position, fees included.
#   event cap         event_fraction * equity on the committed cost of one event identity (slug family proxy here).
#   related-group cap group_fraction * equity, applied only where a verified related-event group identity exists.
TARGET_FRACTION = .50
POSITION_FRACTION = .05
EVENT_FRACTION = .05
GROUP_FRACTION = .10
_EPS = 1e-9
# on a tie the least specific cause is named: an event cap equal to the position cap is not an event-concentration event
_BINDING_ORDER = ('position_cap', 'target_reached', 'cash_shortage', 'event_cap', 'group_cap')


def target_budget(*, equity, cash, committed, event_used, group_used=None, group_known=False, reserved=0.,
                  target_fraction=TARGET_FRACTION, position_fraction=POSITION_FRACTION,
                  event_fraction=EVENT_FRACTION, group_fraction=GROUP_FRACTION):
    """Largest acquisition cost (fees included) the policy allows right now, and the constraint that sets it.

    `reserved` is cash-equivalent target held back for better-ranked opportunities that are already decided and
    scheduled (decision-time information only). Returns a dict with 'budget', 'binding' and, when the budget is zero,
    'blocked_reason' (an execution-journal reason code). Remaining cash or unused target is a valid outcome.
    """
    for name, value in (('equity', equity), ('cash', cash), ('committed', committed), ('event_used', event_used), ('reserved', reserved)):
        if not _finite(value) or value < 0:
            raise ValueError(f'invalid {name}')
    if group_known and (not _finite(group_used) or group_used < 0):
        raise ValueError('invalid group_used')
    for name, value in (('target_fraction', target_fraction), ('position_fraction', position_fraction),
                        ('event_fraction', event_fraction), ('group_fraction', group_fraction)):
        if not _finite(value) or not 0 < value <= 1:
            raise ValueError(f'invalid {name}')
    target = target_fraction * equity
    remaining_target = max(0., target - committed)
    after_reserve = max(0., remaining_target - reserved)
    components = {
        'position_cap': position_fraction * equity,
        'event_cap': max(0., event_fraction * equity - event_used),
        'group_cap': max(0., group_fraction * equity - group_used) if group_known else None,
        'target_reached': after_reserve,
        'cash_shortage': max(0., cash),
    }
    live = {k: v for k, v in components.items() if v is not None}
    budget = min(live.values()) if equity > _EPS else 0.
    binding = next((k for k in _BINDING_ORDER if k in live and abs(live[k] - budget) <= _EPS), 'position_cap')
    if binding == 'target_reached' and reserved > _EPS and remaining_target - budget > _EPS:
        binding = 'reserved_for_better_ranked'
    blocked = None
    if budget <= _EPS:
        budget = 0.
        # the most specific refusal first: a structural cap, then the target, then the reservation, then cash
        if equity <= _EPS:
            blocked = 'cash_shortage'
        elif live['event_cap'] <= _EPS:
            blocked = 'event_cap'
        elif group_known and live['group_cap'] <= _EPS:
            blocked = 'group_cap'
        elif remaining_target <= _EPS:
            blocked = 'target_reached'
        elif after_reserve <= _EPS:
            blocked = 'cash_reserved_for_better_ranked'
        else:
            blocked = 'cash_shortage'
    # dollars the exposure limits (not the target, cash or the position cap) take away from this attempt
    free_of_exposure = min(v for k, v in live.items() if k not in ('event_cap', 'group_cap')) if equity > _EPS else 0.
    exposure_limit = min([live['event_cap']] + ([live['group_cap']] if group_known else []))
    return {'budget': budget, 'binding': binding, 'blocked_reason': blocked, 'equity': equity, 'cash': cash,
            'committed_before': committed, 'target': target, 'remaining_target': remaining_target, 'reserved': reserved,
            'components': {k: v for k, v in components.items()},
            'exposure_limit_shortfall': max(0., free_of_exposure - exposure_limit),
            'related_group_cap_active': bool(group_known)}
