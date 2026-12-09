"""Hypothetical acquisitions on recorded quotes: EM1's ceiling rule, the first quote of the execution window, two portfolios.

No order is sent anywhere. A signal uses only the quote at the decision; an acquisition needs the first recorded book of
[t+600 s, t+660 s] to still offer a price at or under the ceiling, and never takes more than the recorded size.
"""
from __future__ import annotations

import math

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..em1_paper.engine import RATES
from ..em2.economics import ceiling

CAPITAL, MIN_SHARES, VALID = 1000.0, 5.0, (0.02, 0.98)
SEED, B = 20261208, 2000
# Amendment REPLAY-1-A17: a descriptive stress at five times the assumed 1% coefficient (5%), on the same acquisitions. Same shares,
# same prices; only the fee of the cost and of the net result changes. It selects nothing and enters no test.
FEE_STRESS = (5.0, 0.0)


def signals(frame: pl.DataFrame, model: str, actual_books: bool = False) -> list[dict]:
    """One row per accepted signal (at most one side per market and instant). Needs no outcome.

    actual_books=False is VIKE-EXP-1 as run: the second outcome is the mirror of the first book. actual_books=True (the daily
    replay, amendment REPLAY-1-A3) takes the second outcome from its own book and rejects what that book cannot verify."""
    out = []
    for r in frame.iter_rows(named=True):
        ph, se, p = r.get(f'p:{model}'), r.get(f'se:{model}'), r.get('p')
        if p is None or ph is None or se is None or not math.isfinite(ph) or not math.isfinite(se) or not VALID[0] <= p <= VALID[1]:
            continue
        rate = RATES[r['category']]
        best = None
        own = actual_books and r.get('b_ask') is not None
        # Without a verified second book the mirror only decides whether there is something to reject and count.
        for side, prob, ask in (('A', ph, r['ask']), ('B', 1 - ph, r['b_ask'] if own else 1 - r['bid'])):
            top = float(ceiling(prob, se, rate))
            if math.isfinite(top) and 0 < ask < 1 and ask <= top + 1e-12:
                edge = top - ask
                if best is None or edge > best['edge']:
                    best = {'side': side, 'ceiling': top, 'edge': edge, 'decision_ask': ask}
        if best is None:
            continue
        price = size = None
        mirrored = best['side'] == 'B' and not actual_books
        if best['side'] == 'B' and actual_books:
            price, size = r.get('x_b_ask'), r.get('x_b_ask_size')
        elif r['x_ts'] is not None:
            price, size = (1 - r['x_bid'], r['x_bid_size']) if mirrored else (r['x_ask'], r['x_ask_size'])
        status = ('no_execution_quote' if price is None else 'price_above_ceiling' if price > best['ceiling'] + 1e-12 else
                  'size_below_minimum' if size < MIN_SHARES else 'fillable')
        if actual_books:
            if best['side'] == 'B' and (not own or price is None):
                status = 'chosen_side_book_unverified'
            bid = r['bid'] if best['side'] == 'A' else r.get('b_bid')
            best['decision_spread'] = None if bid is None or (best['side'] == 'B' and not own) else best['decision_ask'] - bid
        out.append(best | {'cid': r['cid'], 'event_id': r['event_id'], 't': r['t'], 'category': r['category'], 'rate': rate,
                           'price': price, 'size': size, 'status': status})
    return sorted(out, key=lambda s: (s['t'], -s['edge'], s['cid']))


def simulate(sigs: list, outcomes: dict, arm: str) -> tuple[list, dict]:
    """arm: 'reference' (1% of initial capital per position, 5% per event) or 'TARGET50' (5% of equity per position and event,
    at most 50% of equity committed). Capital returns only after the market's recorded resolution time."""
    cash, open_pos, done = CAPITAL, [], []
    held, notes = set(), {'cash_or_cap': 0, 'already_held': 0}
    deployed_time, last_t, peak = 0.0, None, 0.0

    def release(now):
        nonlocal cash
        still = []
        for pos in open_pos:
            y = outcomes.get(pos['cid'])
            if y is not None and y['resolved_ts'] < now:
                cash += pos['shares'] * pos['payoff']
            else:
                still.append(pos)
        open_pos[:] = still

    for s in sigs:
        if s['status'] != 'fillable':
            continue
        if last_t is not None and s['t'] > last_t:
            deployed_time += sum(p['cost'] for p in open_pos) * (s['t'] - last_t)
        last_t = s['t']
        release(s['t'])
        if (s['cid'], s['side']) in held:
            notes['already_held'] += 1
            continue
        committed = sum(p['cost'] for p in open_pos)
        equity = cash + committed
        event = sum(p['cost'] for p in open_pos if p['event_id'] == s['event_id'])
        budget = (min(0.01 * CAPITAL, 0.05 * CAPITAL - event, cash) if arm == 'reference'
                  else min(0.05 * equity, 0.05 * equity - event, 0.5 * equity - committed, cash))
        fee = s['rate'] * s['price'] * (1 - s['price'])
        shares = min(max(budget, 0.0) / (s['price'] + fee), s['size'])
        if shares < MIN_SHARES:
            notes['cash_or_cap'] += 1
            continue
        y = outcomes.get(s['cid'])
        payoff = None if y is None else (y['y'] if s['side'] == 'A' else 1 - y['y'])
        pos = s | {'shares': shares, 'cost': shares * (s['price'] + fee), 'fee': fee, 'payoff': payoff}
        cash -= pos['cost']
        open_pos.append(pos)
        done.append(pos)
        held.add((s['cid'], s['side']))
        peak = max(peak, sum(p['cost'] for p in open_pos) / max(cash + sum(p['cost'] for p in open_pos), 1e-9))
    first = sigs[0]['t'] if sigs else None
    span = (last_t - first) if last_t is not None and first is not None else 0
    return done, {'skipped': notes, 'peak_utilisation': peak, 'mean_utilisation_between_signals': deployed_time / span / CAPITAL if span else None}


def _pnl(pos, fee_mult=1.0, worse=0.0):
    price = min(pos['price'] + worse, 0.999)
    fee = pos['rate'] * price * (1 - price) * fee_mult
    cost = pos['shares'] * (price + fee)
    return pos['shares'] * pos['payoff'] - cost, cost


def summary(positions: list) -> dict:
    settled = [p for p in positions if p['payoff'] is not None]
    out = {'positions': len(positions), 'settled': len(settled), 'pending': len(positions) - len(settled)}
    if not settled:
        return out
    scenarios = {'base': (1.0, 0.0), 'no_fees': (0.0, 0.0), 'double_fees': (2.0, 0.0), 'one_tick_worse': (1.0, 0.01), 'two_ticks_worse': (1.0, 0.02),
                 'fee_5x': FEE_STRESS}
    for name, (mult, worse) in scenarios.items():
        pnl, cost = map(np.array, zip(*[_pnl(p, mult, worse) for p in settled]))
        out[name] = {'net_usd': float(pnl.sum()), 'cost_usd': float(cost.sum()), 'return_per_dollar': float(pnl.sum() / cost.sum())}
    pnl, cost = map(np.array, zip(*[_pnl(p) for p in settled]))
    events = np.array([p['event_id'] for p in settled])
    instants = np.array([p['t'] for p in settled])
    r = ratio_summary(pnl / cost, cost, events, B, SEED)          # sum(pnl)/sum(cost), events resampled
    by_date = ratio_summary(pnl / cost, cost, instants, B, SEED)  # the same, decision dates resampled
    days = np.unique(instants)
    early = np.isin(instants, days[:len(days) // 2])
    by_event = {e: float(pnl[events == e].sum()) for e in np.unique(events)}
    top = sorted(by_event, key=lambda e: -by_event[e])[:5]
    keep = ~np.isin(events, top)
    gains = sum(v for v in by_event.values() if v > 0)
    out |= {'events': len(by_event), 'win_rate': float(np.mean([p['payoff'] for p in settled])),
            'break_even': float(cost.sum() / sum(p['shares'] for p in settled)),
            'return_per_dollar_95': [r['lo'], r['hi']], 'p_two_sided': r['p'],
            'return_per_dollar_95_by_date': [by_date['lo'], by_date['hi']], 'decision_dates': int(len(days)),
            'halves': [float(pnl[h].sum() / cost[h].sum()) if h.any() else None for h in (early, ~early)],
            'without_5_best_events': float(pnl[keep].sum() / cost[keep].sum()) if keep.any() else None,
            'top_event_share_of_gains': float(max(by_event.values()) / gains) if gains > 0 else None}
    return out


def evaluate_model(frame: pl.DataFrame, model: str, outcomes: dict) -> dict:
    sigs = signals(frame, model)
    out = {'accepted_signals': len(sigs), 'signal_events': len({s['event_id'] for s in sigs}),
           'status': {k: sum(s['status'] == k for s in sigs) for k in ('fillable', 'no_execution_quote', 'price_above_ceiling', 'size_below_minimum')}}
    for arm in ('reference', 'TARGET50'):
        positions, use = simulate(sigs, outcomes, arm)
        out[arm] = summary(positions) | use
    return out
