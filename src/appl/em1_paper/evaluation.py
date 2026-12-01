"""Cluster-level economic and calibration evaluation of one portfolio arm. Outcomes enter only here.

Numbers are computed from the persisted engine journal; nothing is typed in. The unit of inference is the
cluster, never the trade or the snapshot. With few clusters the interval is reported but must not be read as
significance, and the report says so.
"""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import statistics


def _loads(rows):
    return [json.loads(r[0]) for r in rows]


def cluster_bootstrap(values, weights, reps=2000, seed=20261201):
    """Weighted-mean cluster bootstrap. `values` and `weights` are one entry per cluster."""
    n = len(values)
    if n == 0:
        return {'estimate': None, 'ci95': None, 'clusters': 0}
    total = sum(weights)
    estimate = sum(v * w for v, w in zip(values, weights)) / total if total > 0 else None
    if n < 2 or total <= 0:
        return {'estimate': estimate, 'ci95': None, 'clusters': n, 'note': 'fewer than two clusters: no interval'}
    rng, draws = random.Random(seed), []
    for _ in range(reps):
        idx = [rng.randrange(n) for _ in range(n)]
        w = sum(weights[i] for i in idx)
        if w > 0:
            draws.append(sum(values[i] * weights[i] for i in idx) / w)
    draws.sort()
    return {'estimate': estimate, 'ci95': [draws[int(.025 * len(draws))], draws[int(.975 * len(draws)) - 1]],
            'clusters': n, 'method': f'{reps}-rep cluster bootstrap, seed {seed}'}


def evaluate_arm(engine, arm, now, *, cluster_of=None, fee_multipliers=(0., 1., 2.)):
    db = engine.db
    positions = {r['id']: json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM positions WHERE arm=?', (arm,))}
    settlements = {r['id']: json.loads(r['payload']) for r in db.execute(
        'SELECT s.id,s.payload FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm=?', (arm,))}
    decisions = {r['id']: json.loads(r['payload']) for r in db.execute('SELECT id,payload FROM decisions WHERE arm=?', (arm,))}
    report = engine.report(arm, now)
    cluster_of = cluster_of or (lambda p: p['event_id'])
    clusters = {}
    for pid, p in positions.items():
        c = clusters.setdefault(cluster_of(p), {'cost': 0., 'pnl': 0., 'settled_cost': 0., 'weight': 0., 'positions': 0, 'pending': 0})
        c['cost'] += p['total_acquisition_cost']
        c['positions'] += 1
        s = settlements.get(pid)
        if s:
            c['pnl'] += s['realized_pnl']
            c['settled_cost'] += p['total_acquisition_cost']
            weight = p.get('decision_weight')
            c['weight'] += (weight if weight is not None else 0.) * p['total_acquisition_cost']
        else:
            c['pending'] += 1
    settled_clusters = {k: v for k, v in clusters.items() if v['settled_cost'] > 0}
    names = sorted(settled_clusters)
    returns = [settled_clusters[k]['pnl'] / settled_clusters[k]['settled_cost'] for k in names]
    weights = [settled_clusters[k]['weight'] or settled_clusters[k]['settled_cost'] for k in names]
    event_weighted = cluster_bootstrap(returns, weights)
    pnls = sorted((v['pnl'] for v in settled_clusters.values()), reverse=True)
    total_pnl = sum(pnls)
    top = pnls[0] if pnls else 0.
    # Robustness: adverse costs applied after the fact (decisions and ceilings unchanged).
    sensitivity = {}
    for m in fee_multipliers:
        net = 0.
        for pid, s in settlements.items():
            p = positions[pid]
            net += s['payout'] - (p['acquisition_notional'] + m * p['fees'])
        sensitivity[f'fees_x{m:g}'] = net
    fees_paid = sum(p['fees'] for pid, p in positions.items() if pid in settlements)
    settled_cost = sum(positions[pid]['total_acquisition_cost'] for pid in settlements)
    # Calibration of the sides actually bought: predicted side probability vs realised payout fraction.
    calib = []
    for pid, s in settlements.items():
        d = decisions.get(pid)
        if d and d.get('candidates'):
            chosen = next((c for c in d['candidates'] if c['side'] == d['side']), None)
            if chosen:
                fraction = s.get('payout_fraction')
                if fraction is None:
                    fraction = s['payout'] / positions[pid]['shares'] if positions[pid]['shares'] else 0.
                calib.append((chosen['probability'], fraction, chosen['ask']))
    exposure = {}
    for p in positions.values():
        exposure[p['event_id']] = exposure.get(p['event_id'], 0.) + p['total_acquisition_cost']
    daily = {}
    for s in settlements.values():
        day = dt.datetime.fromtimestamp(s['received_at'], dt.timezone.utc).strftime('%Y-%m-%d')
        daily[day] = daily.get(day, 0.) + s['realized_pnl'] / engine.initial_capital
    weights_all = [w for w in weights if w > 0]
    ess = (sum(weights_all) ** 2 / sum(w * w for w in weights_all)) if weights_all else 0.
    return {
        'arm': arm, 'initial_capital': engine.initial_capital, 'positions': len(positions),
        'settled_positions': len(settlements), 'pending_positions': len(positions) - len(settlements),
        'clusters': len(clusters), 'settled_clusters': len(settled_clusters),
        'gross_pnl_settled': total_pnl + fees_paid, 'fees_settled': fees_paid, 'net_pnl_settled': total_pnl,
        'acquisition_cost_total': sum(p['total_acquisition_cost'] for p in positions.values()),
        'acquisition_cost_settled': settled_cost,
        'return_per_dollar_deployed': (total_pnl / settled_cost) if settled_cost else None,
        'final_cost_basis_equity': report['cost_basis_equity'], 'total_return_on_initial': total_pnl / engine.initial_capital,
        'event_weighted_return': event_weighted,
        'effective_cluster_sample_size': ess,
        'profit_concentration': {'largest_cluster_pnl': top, 'share_of_net': (top / total_pnl) if total_pnl > 0 else None,
                                 'net_excluding_largest_cluster': total_pnl - top if pnls else None},
        'peak_event_exposure': max(exposure.values()) if exposure else 0., 'exposure_by_event': exposure,
        'capital_utilization': report['capital_utilization'],
        'daily_returns_by_settlement_day': daily,
        'cost_sensitivity_net_pnl_settled': sensitivity,
        'cost_sensitivity_note': 'fees rescaled after the fact; the frozen price ceiling and decisions are unchanged',
        'calibration': {'n': len(calib),
                        'mean_predicted_probability': statistics.mean(c[0] for c in calib) if calib else None,
                        'mean_realised_payout': statistics.mean(c[1] for c in calib) if calib else None,
                        'mean_ask_paid': statistics.mean(c[2] for c in calib) if calib else None},
        'valuation_basis': 'cost basis; observed-depth liquidation value is a separate field in the engine report',
        'liquidation_valuation_coverage': report['liquidation_valuation_coverage'],
        'inference_note': ('The unit is the cluster. With fewer than about 30 settled clusters the interval is wide and '
                           'dependence between related markets is unknown; this is a measurement, not a significance test.'),
    }
