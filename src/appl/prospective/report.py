"""Aggregate, descriptive reporting of the prospective run. Numbers come from the persisted databases, never typed.

Interim results are DESCRIPTIVE: no significance test is computed here, so nothing can be repeatedly tested and stopped on a good
look. Confirmation happens once, at the end of a registered window, through the registered analysis.
Reported: portfolios (reference and TARGET50 per strategy), performance over time (UTC day), by category, by independent event
group (Gamma event id; related series where known), collection quality, gaps, quota and storage use.
"""
from __future__ import annotations

import json
import math
from datetime import datetime, timezone
from pathlib import Path

from appl.multi_strategy import compare, inventory, ledger, runner

LABEL = ('PROSPECTIVE paper simulation on scheduled public snapshots. Hypothetical: no order, wallet, key or money. Interim figures are descriptive '
         'and are not tested for significance. Confirmation happens once, at the end of the registered window.')


def _day(ts):
    return datetime.fromtimestamp(ts, timezone.utc).strftime('%Y-%m-%d')


def daily_series(series):
    """Last cost-basis point of each UTC day (equity = cash + committed; realised path only)."""
    out = {}
    for pt in series:
        out[_day(pt['ts'])] = {'equity': pt['equity'], 'cash': pt['cash'], 'committed': pt['committed'], 'realized': pt['realized']}
    return [{'day': d, **v} for d, v in sorted(out.items())]


def by_category(positions, category_of):
    cats = {}
    for p in positions:
        c = cats.setdefault(category_of.get(p['condition_id'], 'unknown'), {'acquisitions': 0, 'settled': 0, 'pending': 0, 'cost': 0., 'net_pnl': 0., 'settled_cost': 0.})
        if 'cost' not in p or p['status'] in ('PENDING_EXECUTION', 'REJECTED'):
            continue
        c['acquisitions'] += 1
        c['cost'] += p['cost']
        if p['status'] in ('WON', 'LOST'):
            c['settled'] += 1
            c['net_pnl'] += p['pnl']
            c['settled_cost'] += p['cost']
        else:
            c['pending'] += 1
    for c in cats.values():
        c['net_return_on_settled_cost'] = (c['net_pnl'] / c['settled_cost']) if c['settled_cost'] else None
    return dict(sorted(cats.items()))


def by_event_group(m):
    """Cluster level: one number per event, because the event, not the trade, is the unit of inference."""
    pnl = m.get('event_pnl') or {}
    vals = sorted(pnl.values())
    n = len(vals)
    mean = (sum(vals) / n) if n else None
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else None
    return {'clusters_settled': n, 'cluster_pnl_mean': mean, 'cluster_pnl_sd': sd, 'cluster_pnl_min': vals[0] if vals else None,
            'cluster_pnl_max': vals[-1] if vals else None, 'note': 'descriptive; no interval or p-value is computed in interim reports'}


def build(root, settings, store, engines, cache, now: float) -> dict:
    root = Path(root)
    state = settings['_state_dir']
    markets = store.latest_markets()
    tokens_of = {m['id']: m['tokens'] for m in markets}
    category_of = {m['id']: m['category'] for m in markets}
    frontier = store.frontier(now)
    priority = settings['strategies']['priority']
    base = lambda s: s.split('@', 1)[0]          # 'EM1@exploratory' is EM1's separate exploratory account
    ordered = sorted(engines.engines, key=lambda s: (base(s) not in priority, priority.index(base(s)) if base(s) in priority else 99, s))
    portfolios, ledgers = {}, {}
    for sid in ordered:
        eng = engines.engines[sid]
        arms = tuple(r[0] for r in eng.db.execute('SELECT arm FROM cash ORDER BY arm'))
        led, info = ledger.build_ledger(state / 'engines' / runner.db_name(sid, 'first_row_in_window'), state / 'ledger' / ledger.ledger_name(sid, 'first_row_in_window'),
                                        markets, engines.table, arms, cache, tokens_of, initial_capital=eng.initial_capital, until=frontier)
        ledgers[sid] = {}
        portfolios[sid] = {'priority': base(sid) in priority, 'arms': {}}
        for arm in arms:
            m = ledger.ledger_metrics(led, arm, now, policy_label=inventory.group_of(arm, 'first_row_in_window'))
            portfolios[sid]['arms'][arm] = {
                'summary': {k: v for k, v in m.items() if k not in ('positions', 'series', 'by_event_end', 'event_pnl')},
                'over_time': daily_series(m['series']), 'by_category': by_category(m['positions'], category_of), 'by_event_group': by_event_group(m)}
            ledgers[sid][arm] = {k: v for k, v in m.items() if k not in ('positions', 'series', 'by_event_end', 'event_pnl')}
        led.close()
    controls = {'B2_cash': {'net_return_on_initial_capital': 0.0, 'note': 'no-trade benchmark, exactly zero by construction'}, 'B0_market_implied': {}}
    for sid in ordered:
        rows = compare.brier_rows(engines.engines[sid], settings['portfolios']['arms'][0], cache, tokens_of)
        controls['B0_market_implied'][sid] = ({'resolved_invoked_decisions': len(rows), 'event_clusters': len({r['cluster'] for r in rows}),
                                              'brier_model': sum(r['model'] for r in rows) / len(rows), 'brier_market': sum(r['market'] for r in rows) / len(rows),
                                              'note': 'descriptive; lower is better; no interval or test in interim reports'} if rows else {'resolved_invoked_decisions': 0})
    usage = [dict(r) for r in store.db.execute('SELECT * FROM usage ORDER BY day')]
    quality = {}
    for r in store.db.execute('SELECT kind,reason,SUM(n) n FROM quality GROUP BY kind,reason'):
        quality.setdefault(r['kind'], {})[r['reason']] = r['n']
    gaps = [dict(r) for r in store.db.execute('SELECT start_ts,end_ts,reason FROM gaps ORDER BY id')]
    return {'label': LABEL, 'as_of_utc': datetime.fromtimestamp(now, timezone.utc).isoformat(), 'frontier_utc': datetime.fromtimestamp(frontier, timezone.utc).isoformat(),
            'markets_tracked': len(markets), 'markets_by_category': {c: sum(1 for m in markets if m['category'] == c) for c in sorted(set(category_of.values()))},
            'collection': {'tasks': store.task_counts(), 'quality': quality, 'gaps': gaps, 'usage_by_day': usage, 'observation_rows': engines.row_count},
            'journal_digests': engines.digest(), 'controls': controls, 'portfolios': portfolios, '_ledgers': ledgers}


def dashboard_entry(settings, engines, ledgers, markets) -> dict:
    inv = inventory.build(settings['_state_dir'] / 'engines', markets, None)
    rows = []
    for sid, arms in sorted(ledgers.items()):
        for arm in settings['portfolios']['arms']:
            m = arms.get(arm)
            if m:
                rows.append({'strategy': sid, 'group': m['policy'], 'acquisitions': m['acquisitions'], 'settled': m['settled_positions'], 'pending': m['pending_positions'],
                             'cash': m['available_cash'], 'committed': m['committed_acquisition_cost'], 'cost': m['total_acquisition_cost'], 'fees': m['fees_assumed'],
                             'realized': m['net_realized_pnl'], 'return_initial': m['return_on_initial_capital'], 'win_rate': m['win_rate'],
                             'breakeven': m['breakeven_win_frequency'], 'status': m['economic_results']})
    return {'id': 'PROSPECTIVE-SNAPSHOTS-1', 'label': 'Prospective scheduled snapshots (live paper simulation)', 'warning': LABEL, 'inventory': inv, 'ledger': rows}


def write(root, settings, report: dict, entry: dict, out_dir):
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    public = {k: v for k, v in report.items() if k != '_ledgers'}
    (out_dir / 'status.json').write_text(json.dumps(public, indent=1, sort_keys=True, default=str, allow_nan=False) + '\n')
    (settings['_state_dir'] / 'dashboard_experiment.json').write_text(json.dumps(entry, sort_keys=True, default=str, allow_nan=False))
