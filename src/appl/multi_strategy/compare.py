"""Financial and statistical comparison of every strategy on the shared observations. Outcomes enter here only.

Every number is computed from the persisted engine journals and the shared proof cache. A quantity that cannot be
computed (no acquisition, no settlement, too few clusters) is reported as None with a reason, never as zero.
Three different return concepts are kept apart:
  conditional    return per dollar on the positions actually selected
  unconditional  net P&L per scheduled decision / per condition of the common opportunity universe
  portfolio      cash-constrained return on the initial capital
"""
from __future__ import annotations

import json
import math
import statistics

from appl.em1_paper.evaluation import cluster_bootstrap, evaluate_arm

MIN_CLUSTERS_FOR_INFERENCE = 30
CASH_REASONS = ('cash_shortage', 'cash_shortage_or_insufficient_depth', 'cash_reserved_for_better_ranked')
DEPTH_REASONS = ('insufficient_depth_or_budget', 'insufficient_depth', 'size_below_minimum')
CAP_REASONS = ('event_cap', 'single_open_market')


def slug_family(event_id):
    return event_id


def _rows(engine, arm):
    positions = {r['id']: json.loads(r['payload']) for r in engine.db.execute('SELECT id,payload FROM positions WHERE arm=?', (arm,))}
    settlements = {r['id']: json.loads(r['payload']) for r in engine.db.execute(
        'SELECT s.id,s.payload FROM settlements s JOIN positions p ON p.id=s.id WHERE p.arm=?', (arm,))}
    decisions = [json.loads(r[0]) for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,))]
    executions = {r[0]: json.loads(r[1]) for r in engine.db.execute(
        'SELECT e.id,e.payload FROM executions e JOIN decisions d ON d.id=e.id WHERE d.arm=?', (arm,))}
    return positions, settlements, decisions, executions


def utilization(positions, settlements, initial, window):
    """Time-weighted committed-cost fraction over the decision cohort window. A settled position releases its capital at
    its HISTORICAL availability time (block time), a pending one stays committed: conservative, never invented."""
    lo, hi = window
    if lo is None or hi is None or hi <= lo:
        return None
    events = []
    for pid, p in positions.items():
        t0 = p['opened_at']
        s = settlements.get(pid)
        t1 = (s.get('historical_available_at') if s else None)
        events.append((t0, p['total_acquisition_cost']))
        if t1 is not None and t1 > t0:
            events.append((t1, -p['total_acquisition_cost']))
    events.sort()
    level, last, area, segs, peak = 0., lo, 0., [], 0.
    for t, delta in events + [(hi, 0.)]:
        t = min(max(t, lo), hi)
        if t > last:
            segs.append((t - last, level / initial))
            area += (t - last) * level / initial
            last = t
        level += delta
        peak = max(peak, level / initial)       # the level reached at an event counts even if the window ends there
    total = hi - lo
    if not segs:
        return None
    dur = sum(d for d, _ in segs)
    srt = sorted(segs, key=lambda x: x[1])
    acc, median = 0., srt[-1][1]
    for d, u in srt:
        acc += d
        if acc >= dur / 2:
            median = u
            break
    return {'mean': area / dur, 'median': median, 'peak': peak,
            'time_above_50pct': sum(d for d, u in segs if u > .5) / dur, 'time_above_75pct': sum(d for d, u in segs if u > .75) / dur,
            'time_above_90pct': sum(d for d, u in segs if u > .9) / dur, 'window_seconds': total,
            'basis': 'cost basis; settled positions release capital at the historical block-time availability, pending ones stay committed'}


def arm_metrics(engine, arm, now, funnel_counts=None, *, window=None):
    positions, settlements, decisions, executions = _rows(engine, arm)
    base = evaluate_arm(engine, arm, now, cluster_of=lambda p: p['event_id'])
    initial = engine.initial_capital
    cond_cluster = evaluate_arm(engine, arm, now, cluster_of=lambda p: p['market'])
    settled = {pid: (positions[pid], s) for pid, s in settlements.items()}
    wins = [s['realized_pnl'] for p, s in settled.values() if s['payout'] > 0 and s['realized_pnl'] > 0]
    losses = [s['realized_pnl'] for p, s in settled.values() if s['realized_pnl'] <= 0]
    shares = sum(p['shares'] for p, _ in settled.values())
    cost_settled = sum(p['total_acquisition_cost'] for p, _ in settled.values())
    breakeven = (cost_settled / shares) if shares else None           # cost per $1 of payout, fees included
    won = sum(1 for p, s in settled.values() if s['payout'] > 0)
    holds = [s['historical_available_at'] - p['opened_at'] for p, s in settled.values()
             if s.get('historical_available_at') is not None and s['historical_available_at'] >= p['opened_at']]
    cap_days = sum(p['total_acquisition_cost'] * h / 86400. for (p, s), h in zip(settled.values(), holds)) if holds and len(holds) == len(settled) else None
    by_id = {f"{x['arm']}:{x['market']}:{x['horizon']}": x for x in decisions}
    spread = sum(((c['ask'] - c['bid']) / 2) * positions[pid]['shares'] for pid in positions
                 for d in [by_id.get(pid)] if d
                 for c in d.get('candidates', []) if c['side'] == d['side'])
    pnls = [s['realized_pnl'] for _, s in settled.values()]
    by_cluster = {}
    for p, s in settled.values():
        by_cluster[p['event_id']] = by_cluster.get(p['event_id'], 0.) + s['realized_pnl']
    top5 = sorted(by_cluster.values(), reverse=True)[:5]
    total = sum(pnls)
    reasons = {}
    for e in executions.values():
        if not e.get('executed'):
            reasons[e.get('reason')] = reasons.get(e.get('reason'), 0) + 1
    exposure_cond, exposure_fam = {}, {}
    for p in positions.values():
        exposure_cond[p['market']] = exposure_cond.get(p['market'], 0.) + p['total_acquisition_cost']
        exposure_fam[p['event_id']] = exposure_fam.get(p['event_id'], 0.) + p['total_acquisition_cost']
    opened = [p['opened_at'] for p in positions.values()]
    avail = [s['historical_available_at'] for _, s in settled.values() if s.get('historical_available_at') is not None]
    cohort = (min(d['decision_ts'] for d in decisions), max([e.get('execution_processed_at') or 0 for e in executions.values()] or [0])) if decisions else (None, None)
    w = window or cohort
    cash = engine.db.execute('SELECT amount FROM cash WHERE arm=?', (arm,)).fetchone()[0]
    dec_ages = [max(d['decision_book_age_seconds'].values()) for d in decisions if d.get('decision_book_age_seconds')]
    exe_ages = [e['execution_observed_ts'] - e['earliest_exec_ts'] for e in executions.values()
                if e.get('observation_id') and e.get('execution_observed_ts') is not None and e.get('earliest_exec_ts') is not None]
    committed = sum(p['total_acquisition_cost'] for pid, p in positions.items() if pid not in settlements)
    n_pos = len(positions)
    out = {
        'arm': arm, 'initial_capital': initial, 'acquisitions': n_pos, 'settled_positions': len(settlements),
        'pending_positions': n_pos - len(settlements), 'available_cash': cash, 'committed_capital_pending': committed,
        'final_observed_accounting_equity_cost_basis': cash + committed,
        'gross_pnl_before_fees': (sum(s['payout'] - p['acquisition_notional'] for p, s in settled.values()) if settled else None),
        'fees_assumed': (sum(p['fees'] for p, _ in settled.values()) if settled else None),
        'observed_decision_book_half_spread_cost': spread if n_pos else None,
        'net_realized_pnl': (total if settled else None),
        'total_return_on_initial_capital': (total / initial if settled else None),
        'return_on_deployed_capital_settled': (total / cost_settled if cost_settled else None),
        'event_weighted_return_slug_family': base['event_weighted_return'], 'event_weighted_return_condition': cond_cluster['event_weighted_return'],
        'win_rate': (won / len(settled) if settled else None), 'mean_winning_position': (statistics.mean(wins) if wins else None),
        'mean_losing_position': (statistics.mean(losses) if losses else None),
        'breakeven_win_frequency': breakeven, 'realized_win_frequency': (won / len(settled) if settled else None),
        'winners_needed_to_offset_one_loser': ((-statistics.mean(losses) / statistics.mean(wins)) if wins and losses and statistics.mean(wins) > 0 else None),
        'worst_position': (min(pnls) if pnls else None), 'largest_loss_share_of_deployed': ((-min(pnls) / cost_settled) if pnls and cost_settled else None),
        'position_return_dispersion_std': (statistics.pstdev([s['realized_pnl'] / p['total_acquisition_cost'] for p, s in settled.values()]) if len(settled) > 1 else None),
        'profit_concentration': {'top5_cluster_pnl': sum(top5) if top5 else None, 'share_of_net_profit': (sum(top5) / total if top5 and total > 0 else None),
                                 'net_excluding_top5_clusters': (total - sum(top5) if settled else None), 'clusters_settled': len(by_cluster)},
        'holding_period_seconds': {'mean': statistics.mean(holds) if holds else None, 'median': statistics.median(holds) if holds else None},
        'capital_days_deployed_settled': cap_days, 'total_acquisition_cost': sum(p['total_acquisition_cost'] for p in positions.values()),
        'capital_utilization': utilization(positions, settlements, initial, w) if positions else None,
        'max_same_condition_exposure': max(exposure_cond.values()) if exposure_cond else None,
        'max_related_slug_family_exposure': max(exposure_fam.values()) if exposure_fam else None,
        'max_simultaneous_positions': _max_open(positions, settlements),
        'cash_constrained_rejections': sum(v for k, v in reasons.items() if k in CASH_REASONS),
        'depth_constrained_rejections': sum(v for k, v in reasons.items() if k in DEPTH_REASONS),
        'event_cap_rejections': sum(v for k, v in reasons.items() if k in CAP_REASONS),
        'execution_rejection_reasons': reasons,
        'cost_sensitivity_net_pnl_settled': base['cost_sensitivity_net_pnl_settled'],
        'decision_cohort_period_utc': [cohort[0], cohort[1]],
        'settlement_observation_period_utc': [min(avail) if avail else None, max(avail) if avail else None],
        'drawdown': {'cost_basis_realized_path': _realized_drawdown(settled), 'marked': None,
                     'marked_reason': 'no mark series exists for a one-day outcome-blind replay'},
        'observation_ages_seconds': {'decision_book_oldest_side_median': statistics.median(dec_ages) if dec_ages else None, 'decision_book_max': max(dec_ages) if dec_ages else None,
                                     'execution_observation_after_earliest_median': statistics.median(exe_ages) if exe_ages else None,
                                     'execution_observation_after_earliest_max': max(exe_ages) if exe_ages else None,
                                     'decisions_with_a_recorded_age': len(dec_ages), 'executions_with_an_observation': len(exe_ages)},
        'independent_units_among_positions': {'conditions': len(exposure_cond), 'slug_families': len(exposure_fam),
                                              'event_identity': 'UNKNOWN: condition and slug-family counts are not confirmed independent events'},
        'unconditional': {'net_pnl_per_scheduled_decision': (total / len(decisions) if settled and decisions else None),
                          'scheduled_decisions': len(decisions)},
    }
    if not n_pos:
        out['economic_results'] = 'UNAVAILABLE: no simulated acquisition'
    elif not settlements:
        out['economic_results'] = 'PENDING: acquisitions exist and none is settled'
    elif len(settlements) < n_pos:
        out['economic_results'] = 'PARTIAL: some positions are still pending'
    else:
        out['economic_results'] = 'COMPLETE for this cohort'
    return out


def _max_open(positions, settlements):
    ev = []
    for pid, p in positions.items():
        ev.append((p['opened_at'], 1))
        t1 = (settlements.get(pid) or {}).get('historical_available_at')
        if t1 is not None and t1 > p['opened_at']:
            ev.append((t1, -1))
    cur = best = 0
    for _, d in sorted(ev):
        cur += d
        best = max(best, cur)
    return best


def _realized_drawdown(settled):
    path = sorted((s.get('historical_available_at') or math.inf, s['realized_pnl']) for _, s in settled.values())
    if not path:
        return None
    eq = peak = dd = 0.
    for _, x in path:
        eq += x
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    return dd


# --- predictive replication and multiple comparisons ------------------------------------------------------------------
def holm(pvalues: dict) -> dict:
    """Holm-Bonferroni adjusted p-values over the registered hypothesis family. None stays None (not testable)."""
    live = sorted((p, k) for k, p in pvalues.items() if p is not None)
    m, out, running = len(live), {k: None for k in pvalues}, 0.
    for i, (p, k) in enumerate(live):
        running = max(running, min(1., (m - i) * p))
        out[k] = running
    return out


def replication_gap(rows, *, min_clusters=MIN_CLUSTERS_FOR_INFERENCE, seed=0):
    """rows: dicts with q (price of the named contract at the decision), z (1 if it won), cluster, weight. Descriptive unless
    there are at least `min_clusters` clusters, in which case the event-level binary test of the V3 statistics is used."""
    if not rows:
        return {'n': 0, 'clusters': 0, 'gap': None, 'ci95': None, 'p': None, 'status': 'UNAVAILABLE: no resolved in-cell decision'}
    import numpy as np
    from appl.calibration.stats import event_level_binary
    q = np.array([r['q'] for r in rows], float)
    z = np.array([r['z'] for r in rows], float)
    w = np.array([r.get('weight') or 1. for r in rows], float)
    cl = np.array([r['cluster'] for r in rows])
    n_clusters = len(set(cl.tolist()))
    gap = float((w * (z - q)).sum() / w.sum())
    if n_clusters < min_clusters:
        boot = cluster_bootstrap([float((w[cl == c] * (z[cl == c] - q[cl == c])).sum() / w[cl == c].sum()) for c in sorted(set(cl.tolist()))],
                                 [float(w[cl == c].sum()) for c in sorted(set(cl.tolist()))], seed=20261202)
        return {'n': len(rows), 'clusters': n_clusters, 'gap': gap, 'ci95': boot.get('ci95'), 'p': None, 'frequency': float((w * z).sum() / w.sum()),
                'mean_price': float((w * q).sum() / w.sum()),
                'status': f'DESCRIPTIVE ONLY: {n_clusters} clusters is below the registered minimum of {min_clusters}'}
    r = event_level_binary(q, z, w, cl, seed=seed)
    return {'n': len(rows), 'clusters': n_clusters, 'gap': gap, 'ci95': [r['lo'], r['hi']], 'p': r['p'], 'frequency': float((w * z).sum() / w.sum()),
            'mean_price': float((w * q).sum() / w.sum()), 'status': 'TESTED (event-level binary inference, conservative)'}


# --- the whole comparison ----------------------------------------------------------------------------------------------
PRIMARY_ARM = 'S1-P0-T600'
CELL_IDS = ('CAL60-30D', 'CAL70-24H', 'CAL70-6H', 'FAV90', 'FAV98')
C5_IDS = ('C5-LOGISTIC-1H', 'C5-HIER-1H')


def _payout_fraction(cache, market_tokens, condition, token):
    rec = cache.get(condition, market_tokens[condition]) if cache is not None else None
    if not rec or rec.get('status') != 'verified':
        return None
    return rec['token_payouts'].get(str(token))


def replication_rows(engine, arm, cache, tokens_of, side):
    rows = []
    for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,)):
        d = json.loads(r[0])
        if not d.get('strategy_invoked'):
            continue
        named = [a for a in (d.get('strategy_decision') or {}).get('assessments', []) if a.get('note') is None]
        if not named:
            continue
        ref = (d.get('reference') or {}).get('value')
        idx = 0 if side == 'A' else 1
        z = _payout_fraction(cache, tokens_of, d['market'], tokens_of[d['market']][idx])
        if ref is None or z is None:
            continue
        rows.append({'q': ref if side == 'A' else 1 - ref, 'z': z, 'cluster': d['event_id'], 'market': d['market']})
    fam = {}
    for x in rows:
        fam[x['cluster']] = fam.get(x['cluster'], 0) + 1
    for x in rows:
        x['weight'] = 1.0 / fam[x['cluster']]
    return rows


def brier_rows(engine, arm, cache, tokens_of):
    out = []
    for r in engine.db.execute('SELECT payload FROM decisions WHERE arm=?', (arm,)):
        d = json.loads(r[0])
        if d.get('p_hat') is None or not d.get('strategy_invoked'):
            continue
        ref = (d.get('reference') or {}).get('value')
        y = _payout_fraction(cache, tokens_of, d['market'], tokens_of[d['market']][0])
        if ref is None or y is None:
            continue
        out.append({'model': (d['p_hat'] - y) ** 2, 'market': (ref - y) ** 2, 'cluster': d['event_id'], 'market_id': d['market']})
    return out


def brier_comparison(rows, min_clusters=MIN_CLUSTERS_FOR_INFERENCE):
    if not rows:
        return {'n': 0, 'clusters': 0, 'status': 'UNAVAILABLE: no resolved invoked decision'}
    clusters = {}
    for r in rows:
        c = clusters.setdefault(r['cluster'], [0., 0., 0])
        c[0] += r['model'] - r['market']
        c[2] += 1
    vals = [v[0] / v[2] for v in clusters.values()]
    wts = [float(v[2]) for v in clusters.values()]
    boot = cluster_bootstrap(vals, wts, seed=20261202)
    out = {'n': len(rows), 'clusters': len(clusters), 'brier_model': sum(r['model'] for r in rows) / len(rows),
           'brier_market_B0': sum(r['market'] for r in rows) / len(rows), 'difference_model_minus_market': boot['estimate'], 'ci95': boot.get('ci95'),
           'negative_means_model_better': True}
    if len(clusters) < min_clusters:
        out.update(p=None, status=f'DESCRIPTIVE ONLY: {len(clusters)} clusters is below the registered minimum of {min_clusters}')
    else:
        import numpy as np
        from appl.calibration.stats import ratio_summary
        ids = sorted(clusters)
        res = ratio_summary(np.array(vals), np.array(wts), np.array(ids))
        out.update(p=res['p'], status='TESTED (cluster-robust normal and bootstrap)')
    return out


def shortlist_screen(m):
    """Descriptive screen, not a significance test. Returns (verdict, reasons)."""
    if m['acquisitions'] == 0:
        return 'NOT SHORTLISTED', ['no simulated acquisition']
    if m['settled_positions'] == 0:
        return 'PENDING', ['acquisitions exist but none is settled']
    reasons = []
    sens = m['cost_sensitivity_net_pnl_settled']
    if sens.get('fees_x1', 0) <= 0:
        reasons.append('net P&L is not above zero under the 1x fee assumption')
    if sens.get('fees_x2', 0) <= 0:
        reasons.append('net P&L is not above zero under the 2x fee sensitivity')
    conc = m['profit_concentration']
    if conc['clusters_settled'] <= 5:
        reasons.append('five or fewer settled clusters: concentration cannot be assessed')
    elif conc['net_excluding_top5_clusters'] is not None and conc['net_excluding_top5_clusters'] <= 0:
        reasons.append('profit is dominated by the five largest clusters')
    if m['pending_positions']:
        reasons.append(f"{m['pending_positions']} positions still pending")
    return ('SHORTLIST' if not reasons else 'NOT SHORTLISTED'), reasons


def compare_all(engines, cache, markets, counts, now, strategies_meta):
    """engines: {(strategy_id, mode): Engine}; markets: manifest markets; counts: {(sid, mode): replay counts}."""
    tokens_of = {m['id']: m['tokens'] for m in markets}
    execution, portfolio = {}, {}
    for (sid, mode), eng in sorted(engines.items()):
        arms = [r[0] for r in eng.db.execute('SELECT arm FROM cash ORDER BY arm')]
        execution.setdefault(sid, {})[mode] = {}
        portfolio.setdefault(sid, {})[mode] = {}
        from appl.multi_strategy.runner import funnel
        for arm in arms:
            execution[sid][mode][arm] = funnel(eng, counts[(sid, mode)], arm)
            m = arm_metrics(eng, arm, now)
            m['screen'] = shortlist_screen(m)
            portfolio[sid][mode][arm] = m
    # predictive replication and multiple comparison bookkeeping
    stats = {'replication': {}, 'c5_predictive': {}, 'controls': {}}
    pvals = {}
    for sid in CELL_IDS:
        eng = engines.get((sid, 'first_row_in_window'))
        if eng is None:
            stats['replication'][sid] = {'status': 'UNAVAILABLE: rule could not be frozen (too few training clusters)'}
            pvals[f'REP-{sid}'] = None
            continue
        side = strategies_meta[sid]['config']['side']
        res = replication_gap(replication_rows(eng, PRIMARY_ARM, cache, tokens_of, side))
        res['hypothesis'] = f'REP-{sid}'
        res['direction'] = f'positive gap = the named side {side} wins more often than priced'
        stats['replication'][sid] = res
        pvals[f'REP-{sid}'] = res['p']
    for sid in C5_IDS:
        eng = engines.get((sid, 'first_row_in_window'))
        res = brier_comparison(brier_rows(eng, PRIMARY_ARM, cache, tokens_of)) if eng else {'status': 'UNAVAILABLE'}
        stats['c5_predictive'][sid] = res
        pvals[f'REP-{sid}'] = res.get('p')
    stats['holm_adjusted_p_secondary_family'] = holm(pvals)
    stats['secondary_family'] = {'size': len(pvals), 'correction': 'Holm-Bonferroni', 'raw_p': pvals,
                                 'note': 'a hypothesis with fewer than 30 clusters has no p-value and is descriptive only'}
    em1 = portfolio.get('EM1', {}).get('first_row_in_window', {}).get(PRIMARY_ARM)
    stats['primary_H_EM1_NET'] = {'arm': PRIMARY_ARM, 'metric': 'net return per dollar deployed, settled positions',
                                  'estimate': None if not em1 else em1['return_on_deployed_capital_settled'],
                                  'event_weighted_slug_family': None if not em1 else em1['event_weighted_return_slug_family'],
                                  'inference': 'none claimed: a single UTC day cannot support a significance claim',
                                  'status': (em1['economic_results'] if em1 else 'UNAVAILABLE')}
    stats['controls'] = {'B0_market_implied': 'predictive control: Brier of the market-implied probability is reported beside each C5 model above',
                         'B1_favourite_benchmark': (portfolio.get('B1-FAV-BENCH', {}).get('first_row_in_window', {}).get(PRIMARY_ARM) or {}).get('economic_results', 'UNAVAILABLE'),
                         'B2_cash': {'net_return_on_initial_capital': 0.0, 'note': 'no-trade benchmark, exactly zero by construction'}}
    return {'strategy_execution_comparison': execution, 'portfolio_comparison': portfolio, 'statistical_evaluation': stats}
