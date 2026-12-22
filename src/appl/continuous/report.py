"""The daily report, computed from the journal alone. Simulated results and the data subscription are kept apart: the
subscription is a cost of the research, never netted into an investment return.
"""
from __future__ import annotations

import collections
from datetime import datetime, timezone

from . import accounts


def _day(t_ms: int) -> str:
    return datetime.fromtimestamp(t_ms / 1000, timezone.utc).date().isoformat()


def account_summary(positions: list, proofs: dict, start_s: float, now_s: float) -> dict:
    book = [accounts.replay.settled(p, proofs) for p in positions]
    done = sorted((p for p in book if p['payoff'] is not None and p['available_at'] < now_s), key=lambda p: p['available_at'])
    open_ = [p for p in book if p not in done]
    pnl = [p['shares'] * p['payoff'] - p['cost'] for p in done]
    equity = peak = accounts.CAPITAL
    drawdown = 0.0
    for x in pnl:                                             # realised equity in order of settlement; open positions at cost
        equity += x
        peak = max(peak, equity)
        drawdown = max(drawdown, (peak - equity) / peak)
    groups = collections.Counter()
    for p in open_:
        groups[p['group']] += p['cost']
    locked = sum(p['cost'] for p in open_)
    span = max(now_s - start_s, 1.0)
    held = sum(p['cost'] * max(0.0, min(p['available_at'] or now_s, now_s) - p['t'] / 1000) for p in book)
    cost = sum(p['cost'] for p in done)
    return {'positions': len(book), 'settled': len(done), 'pending': len(open_), 'net_settled_usd': sum(pnl),
            'return_on_deployed': sum(pnl) / cost if cost else None, 'locked_usd': locked,
            'mean_capital_utilisation': held / span / accounts.CAPITAL, 'max_drawdown_realised': drawdown,
            'largest_group_share_of_open': max(groups.values()) / locked if locked else None,
            'events': len({p['event_id'] for p in book}), 'dates': len({_day(p['t']) for p in book})}


def build(records: list, proofs: dict, now_ms: int, usage: dict | None = None, subscription: dict | None = None,
          day: str | None = None) -> dict:
    """Totals for the whole journal; `today` for the UTC day of `now_ms` (or `day`)."""
    day = day or _day(now_ms)
    markets, positions = {}, collections.defaultdict(list)
    seen, signals, results = [], [], []
    telemetry = collections.Counter()
    latency, disconnects = [], 0
    start = None
    for r in records:
        kind = r['kind']
        start = start if start is not None else r.get('t')
        if kind == 'market':
            markets[r['cid']] = r
        elif kind == 'seen':
            seen.append(r)
        elif kind == 'signal':
            signals.append(r)
        elif kind == 'order_result':
            results.append(r)
            for name, p in r['positions'].items():
                positions[name].append(p)
        elif kind == 'counters':
            telemetry.update(r['counters'])
            latency.append(r['latency_ms'])
        elif kind == 'disconnect':
            disconnects += 1
    admitted = [m['market'] for m in markets.values() if m['refused'] is None]
    primary = next((r['config']['latencies_ms'][0] for r in records if r['kind'] == 'config'), None)
    today = lambda rows: [r for r in rows if _day(r['t']) == day]
    fills = [r for r in results if r['latency_ms'] == primary]
    by = lambda rows, *keys: dict(sorted(collections.Counter('|'.join(str(r[k]) for k in keys) for r in rows).items()))
    return {
        'day_utc': day,
        'markets': {'discovered': len(markets), 'monitored': len(admitted),
                    'by_category': dict(collections.Counter(m['category'] for m in admitted)),
                    'refused_reasons': dict(collections.Counter(m['refused'] for m in markets.values() if m['refused'])),
                    'with_a_scored_quote': len({r['cid'] for r in seen})},
        'observations': {'received': telemetry['events_received'], 'evaluations': telemetry['evaluations'],
                         'market_horizons_seen': by(seen, 'design', 'model'),
                         'rejections': {k.split(':', 1)[1]: v for k, v in telemetry.items() if k.startswith('rejected:')}},
        'signals': {'unique_total': len(signals), 'unique_today': len(today(signals)), 'by_design_model': by(signals, 'design', 'model'),
                    'events': len({s['event_id'] for s in signals})},
        'acquisitions': {'by_status': by(fills, 'status'), 'sensitivity_by_latency_status': by(results, 'latency_ms', 'status'),
                         'positions_opened': sum(len(r['positions']) for r in fills),
                         'not_taken': dict(collections.Counter(w for r in fills for w in r['not_taken'].values()))},
        'accounts': {name: account_summary(ps, proofs, (start or now_ms) / 1000, now_ms / 1000)
                     for name, ps in sorted(positions.items())},
        'data_quality': {'voided': {k: v for k, v in telemetry.items() if k.startswith('voided:')},
                         'duplicates': telemetry['duplicate'], 'disconnections': disconnects,
                         'latency_ms_by_flush': latency[-3:], 'gap_voids': telemetry['voided:gap']},
        'consumption': usage or {},
        'research_operating_cost_not_netted': subscription or {'data_subscription_usd': 0.0},
    }


def render(report: dict) -> str:
    lines = [f"# Continuous scanner report, {report['day_utc']}", '', 'Paper only: no order exists. Interim figures are not a test.', '']
    m, o, s, a = report['markets'], report['observations'], report['signals'], report['acquisitions']
    lines += [f"* Markets: {m['discovered']} discovered, {m['monitored']} monitored, {m['with_a_scored_quote']} with a scored quote.",
              f"* By category: {m['by_category']}. Refused: {m['refused_reasons']}.",
              f"* Observations: {o['received']} rows received, {o['evaluations']} evaluations. Rejections: {o['rejections']}.",
              f"* Signals: {s['unique_total']} unique ({s['unique_today']} today) on {s['events']} events.",
              f"* Simulated acquisitions: {a['by_status']}. Positions opened: {a['positions_opened']}. Not taken: {a['not_taken']}.",
              f"* Data quality: {report['data_quality']}.", f"* Consumption: {report['consumption']}.", '',
              '| Account | Positions | Settled | Pending | Net settled | Return on deployed | Utilisation | Drawdown | Largest group |',
              '|---|---:|---:|---:|---:|---:|---:|---:|---:|']
    pct = lambda v: 'n/a' if v is None else f'{v:.1%}'
    for name, x in report['accounts'].items():
        lines.append(f"| {name.replace('|', ', ')} | {x['positions']} | {x['settled']} | {x['pending']} | {x['net_settled_usd']:.2f} "
                     f"| {pct(x['return_on_deployed'])} | {pct(x['mean_capital_utilisation'])} | {pct(x['max_drawdown_realised'])} "
                     f"| {pct(x['largest_group_share_of_open'])} |")
    cost = report['research_operating_cost_not_netted']
    lines += ['', f"Data subscription (a research cost, not part of any return): {cost}."]
    return '\n'.join(lines) + '\n'
