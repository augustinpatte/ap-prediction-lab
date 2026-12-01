"""Bounded S1/S2/S5/S10 allocation comparison on the consumed A2 journal.

Exploratory L2 only: assumed prices, assumed fees and cost-basis marks. It is
not independent evidence and must not be read as a profitability forecast.
"""
from __future__ import annotations

import collections
import datetime as dt
import json
import statistics
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/em1_economic'
FRACTIONS = {'S1': .01, 'S2': .02, 'S5': .05, 'S10': .10}
POLICIES = ('P0', 'P1', 'P2R', 'P2')
POLICY_DEFINITIONS = {
    'P0': 'no per-market or per-event limit',
    'P1': 'one open position per market',
    'P2R': 'ORIGINAL A2 REFERENCE: reject a position whose full cost would push event exposure above the event cap',
    'P2': 'LIVE ENGINE RULE: top the position up to the remaining event allowance (partial acquisition); a distinct configuration, not the A2 reference',
}
EVENT_CAP = 50.


def reconstruct(rows):
    out = []
    for r in rows:
        if r['reason'] in ('input_outside_valid_range', 'no_price_after_latency', 'no_model_for_horizon') or r.get('entry_price_A') is None or r.get('fee_rate') is None:
            continue
        p, q, ph, se, rate = (r[k] for k in ('observed_price_at_signal', 'entry_price_A', 'p_hat', 'se', 'fee_rate'))
        from appl.entry_models.pricing import price_ceiling, ev_at
        candidates = []
        for side, value, pt, px in (('A', ph, p, q), ('B', 1 - ph, 1 - p, 1 - q)):
            ceiling = price_ceiling(value, se, 1, rate)
            ask = min(pt + .01, .999)
            candidates.append((ceiling is not None and ask <= ceiling + 1e-12, ev_at(value, ask, rate), side, px, ceiling))
        ok, _, side, px, ceiling = max(candidates, key=lambda c: c[:2])
        ask = min(px + .01, .999)
        if ok and ask <= ceiling + 1e-12:
            out.append({**r, 'side': side, 'assumed_ask': ask, 'reference': px,
                        'fee': rate * ask * (1 - ask), 'ceiling': ceiling})
    return out


def simulate(rows, fraction, policy):
    settled = [r for r in rows if r['y'] is not None and r.get('closed_ts') is not None and r['closed_ts'] > r['entry_grid_ts']]
    settled.sort(key=lambda r: (r['entry_grid_ts'], r['market_id'], r['horizon']))
    cash = 1000.
    stake = cash * fraction
    active, seen = {}, set()
    profits = collections.defaultdict(float)
    timeline, rejections = [], collections.Counter()
    realized = fees = bought = 0.
    max_concurrent = max_event = 0
    executed = 0
    event_exposure = collections.defaultdict(float)
    wins = 0
    costs, partial_fills, capped, first_cost, event_cost = [], 0, set(), {}, collections.defaultdict(float)
    events = sorted([(r['entry_grid_ts'], 1, i, r) for i, r in enumerate(settled)] +
                    [(r['closed_ts'], 0, i, r) for i, r in enumerate(settled)])

    def mark(t):
        committed = sum(x['cost'] for x in active.values())
        equity = cash + committed
        point = {'timestamp': float(t), 'cash': cash, 'committed': committed,
                 'equity': equity, 'realized': realized}
        if timeline and timeline[-1]['timestamp'] == float(t):
            timeline[-1] = point
        else:
            timeline.append(point)

    mark(events[0][0] - 1)
    for t, kind, index, row in events:
        if kind == 0:
            if index not in active:
                continue
            item = active.pop(index)
            event_exposure[item['event']] -= item['cost']
            payout = item['shares'] * (row['y'] if item['side'] == 'A' else 1 - row['y'])
            cash += payout
            pnl = payout - item['cost']
            realized += pnl
            profits[row['event_id']] += pnl
        else:
            if policy == 'P1' and any(x['market'] == row['market_id'] for x in active.values()):
                rejections['single_market'] += 1
                continue
            if policy in ('P2', 'P2R') and event_exposure[row['event_id']] >= EVENT_CAP - 1e-9:
                rejections['event_cap'] += 1
                continue
            unit = row['assumed_ask'] + row['fee']
            shares = stake / row['assumed_ask']
            if policy in ('P2', 'P2R'):
                available_event = EVENT_CAP - event_exposure[row['event_id']]
                if available_event <= 1e-9:
                    rejections['event_cap'] += 1
                    continue
                if policy == 'P2R' and shares * unit > available_event + 1e-9:
                    rejections['event_cap'] += 1
                    continue
                shares = min(shares, available_event / unit)
            fee = shares * row['fee']
            cost = shares * unit
            if shares < 5:
                rejections['minimum_shares'] += 1
                continue
            if cash + 1e-9 < cost:
                rejections['cash'] += 1
                continue
            if policy == 'P2' and shares < stake / row['assumed_ask'] - 1e-9:
                partial_fills += 1
            costs.append(cost)
            first_cost.setdefault(row['event_id'], cost)
            event_cost[row['event_id']] += cost
            cash -= cost
            fees += fee
            bought += cost
            executed += 1
            wins += int((row['y'] if row['side'] == 'A' else 1 - row['y']) > .5)
            active[index] = {'shares': shares, 'cost': cost, 'event': row['event_id'],
                             'side': row['side'], 'market': row['market_id']}
            seen.add(row['market_id'])
            event_exposure[row['event_id']] += cost
            if event_exposure[row['event_id']] >= EVENT_CAP - 1e-9:
                capped.add(row['event_id'])
            max_concurrent = max(max_concurrent, len(active))
            max_event = max(max_event, max(event_exposure.values()))
        mark(t)
    if not timeline:
        return {'available': False, 'reason': 'no settled rows'}
    total_seconds = timeline[-1]['timestamp'] - timeline[0]['timestamp']
    utilisation = []
    for before, after in zip(timeline, timeline[1:]):
        if after['timestamp'] > before['timestamp']:
            equity = max(before['equity'], 1e-9)
            utilisation.append((after['timestamp'] - before['timestamp'], before['committed'] / equity))
    weights = sum(seconds for seconds, _ in utilisation)
    mean_u = sum(seconds * value for seconds, value in utilisation) / weights if weights else 0.
    ordered = sorted(utilisation, key=lambda item: item[1])
    median_u, cumulative = None, 0.
    for seconds, value in ordered:
        cumulative += seconds
        if cumulative >= weights / 2:
            median_u = value
            break
    thresholds = {f'above_{pct}pct': (sum(seconds for seconds, value in utilisation if value >= pct / 100) / weights if weights else None)
                  for pct in (50, 75, 90)}
    return {
        'allocation': f'S{round(fraction * 100)}',
        'policy': policy,
        'policy_definition': POLICY_DEFINITIONS[policy],
        'executed': executed,
        'realized_net_profit': realized,
        'final_equity': cash,
        'return_on_initial': realized / 1000.,
        'return_on_deployed': realized / bought if bought else None,
        'fees_assumed': fees,
        'total_acquisition_cost': bought,
        'win_rate': wins / executed if executed else None,
        'mean_utilisation': mean_u,
        'median_utilisation': median_u,
        'peak_utilisation': max((value for _, value in utilisation), default=0.),
        **{f'fraction_of_time_{key}': value for key, value in thresholds.items()},
        'capital_days_deployed': sum(seconds * value for seconds, value in utilisation) / 86400,
        'observed_days': total_seconds / 86400,
        'max_concurrent_positions': max_concurrent,
        'max_event_exposure': max_event,
        'rejections': dict(rejections),
        'unique_events': len(profits),
        'position_cost_quantiles': ({f'p{q}': sorted(costs)[min(len(costs) - 1, int(len(costs) * q / 100))] for q in (10, 50, 90)}
                                    if costs else None),
        'partial_fills': partial_fills,
        'events_that_exhausted_the_cap': len(capped),
        'first_entry_share_of_event_capital': (sum(first_cost.values()) / sum(event_cost.values()) if event_cost else None),
        'opportunities_offered': len(settled),
        'rejection_rate': (sum(rejections.values()) / len(settled)) if settled else None,
        'profit_concentration_top5_share': (sum(sorted(profits.values(), reverse=True)[:5]) / realized if realized > 0 else None),
    }


def main():
    rows = [json.loads(line) for line in (ROOT / 'data/derived/v3/journal_a2.jsonl').open()]
    reconstructed = reconstruct(rows)
    results = [simulate(reconstructed, fraction, policy)
               for fraction in FRACTIONS.values() for policy in POLICIES]
    OUT.mkdir(parents=True, exist_ok=True)
    payload = {
        'evidence_level': 'L2 exploratory',
        'source': 'data/derived/v3/journal_a2.jsonl',
        'label': 'Consumed A2 outcomes; assumed prices and fees; not independent and not prospective',
        'policy_definitions': POLICY_DEFINITIONS,
        'p2_reference_note': 'P2R reproduces the original A2 reference (1520 executions, 1182.06 at S1). The earlier campaign table labelled P2 used the partial top-up rule.',
        'initial_capital': 1000,
        'event_cap_usd': EVENT_CAP,
        'reconstructed_accepted': len(reconstructed),
        'results': results,
        'warnings': [
            'Larger stakes do not linearly scale profit; depth, fees and concentration change.',
            'The event cap remains five percent of initial capital for every allocation arm.',
            'P2R is the original A2 reference rule; P2 is the live-engine partial top-up rule. They are different configurations.',
            'Related-event exposure is unavailable in this journal; event_id is the only cluster key.',
            'Cost-basis marks ignore unrealized market movement.',
        ],
    }
    (OUT / 'capital_allocation_comparison.json').write_text(json.dumps(payload, indent=2, allow_nan=False) + '\n')
    lines = ['# Capital allocation comparison (L2 exploratory)', '',
             'Consumed A2 outcomes, assumed prices and fees. Not independent evidence.', '',
             '| Arm | Policy | Executed | Net profit | Return on initial | Mean util. | Median util. | Peak util. | Max event |',
             '|---|---|---:|---:|---:|---:|---:|---:|---:|']
    def pct(v):
        return 'n/a' if v is None else f'{v:.1%}'
    for item in results:
        lines.append(f"| {item['allocation']} | {item['policy']} | {item['executed']} | "
                     f"${item['realized_net_profit']:.2f} | {item['return_on_initial']:.2%} | "
                     f"{pct(item['mean_utilisation'])} | {pct(item['median_utilisation'])} | "
                     f"{pct(item['peak_utilisation'])} | ${item['max_event_exposure']:.2f} |")
    (OUT / 'capital_allocation_comparison.md').write_text('\n'.join(lines) + '\n')
    print(json.dumps({'reconstructed': len(reconstructed), 'rows': len(results)}, indent=2))


if __name__ == '__main__':
    main()
