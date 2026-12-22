"""The registered comparison of observation designs (preregistration_continuous_1.yaml). Computed from the journal and verified
proofs only. Nothing here selects a threshold.

Dependence: the unit is the event cluster, never the signal. Every interval is computed twice, resampling event clusters and
resampling scheduled end dates, and the LESS favourable of the two is the one that counts.
"""
from __future__ import annotations

import collections
from datetime import datetime, timezone

import numpy as np

from . import accounts, frozen, windows

SEED, REPS, ALPHA = 20261222, 10_000, 0.05
MINIMUM = {'settled_positions': 200, 'event_clusters': 100, 'end_dates': 20}
PRIMARY = ('all', 'reference')
FEE_STRESS = (1.0, 2.0, 5.0)


def _day(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).date().isoformat()


def bootstrap(by_unit: dict, reps: int = REPS, seed: int = SEED) -> dict:
    """Sum over resampled units: estimate, 95% interval and the one-sided p of 'the sum is not above zero'."""
    values = np.array([by_unit[k] for k in sorted(by_unit)], float)
    if len(values) < 2:
        return {'units': len(values), 'estimate': float(values.sum()), 'lo': None, 'hi': None, 'p': None}
    rng = np.random.default_rng(seed)
    sums = np.concatenate([values[rng.integers(0, len(values), (500, len(values)))].sum(axis=1) for _ in range(reps // 500)])
    return {'units': len(values), 'estimate': float(values.sum()), 'lo': float(np.quantile(sums, .025)),
            'hi': float(np.quantile(sums, .975)), 'p': float((np.sum(sums <= 0) + 1) / (len(sums) + 1))}


def holm(p: dict, alpha: float = ALPHA) -> dict:
    """name -> passes, with a missing p (no data) counted as a test that was made and failed."""
    order = sorted(p, key=lambda k: (p[k] is None, p[k] if p[k] is not None else 1.0, k))
    out, still = {}, True
    for i, name in enumerate(order):
        still = still and p[name] is not None and p[name] <= alpha / (len(order) - i)
        out[name] = still
    return out


def _pnl(positions: list, proofs: dict, now_s: float, fee_mult: float = 1.0) -> tuple[dict, dict, int]:
    """(P&L by event cluster, P&L by scheduled end date, settled count) of the settled positions."""
    events, dates, settled = collections.defaultdict(float), collections.defaultdict(float), 0
    for p in positions:
        s = accounts.replay.settled(p, proofs)
        if s['payoff'] is None or not s['available_at'] < now_s:
            continue
        fee = p['rate'] * p['price'] * (1 - p['price'])
        x = p['shares'] * (s['payoff'] - p['price'] - fee_mult * fee)
        events[p['event_id']] += x
        dates[_day(p['end_ts'])] += x
        settled += 1
    return events, dates, settled


def _difference(a: dict, b: dict) -> dict:
    return {k: a.get(k, 0.0) - b.get(k, 0.0) for k in set(a) | set(b)}


def _both(a: tuple, b: tuple) -> dict:
    by_event = bootstrap(_difference(a[0], b[0]))
    by_date = bootstrap(_difference(a[1], b[1]))
    ps = [x['p'] for x in (by_event, by_date)]
    return {'by_event': by_event, 'by_end_date': by_date, 'p_conservative': None if None in ps else max(ps)}


def build(records: list, proofs: dict, now_ms: int) -> dict:
    now_s = now_ms / 1000
    primary = next(r['config']['latencies_ms'][0] for r in records if r['kind'] == 'config')
    signals = {r['id']: r for r in records if r['kind'] == 'signal'}
    fillable, positions = collections.defaultdict(list), collections.defaultdict(list)
    for r in records:
        if r['kind'] == 'order_result' and r['latency_ms'] == primary:
            if r['status'] == 'fillable':
                s = signals[r['id']]
                fillable[(s['design'], s['model'])].append(s)
            for name, p in r['positions'].items():
                positions[name].append(p)
    stamps = [r['t'] for r in records if r.get('t')]
    days = []
    if stamps:
        first, last = min(stamps) // 86_400_000, max(stamps) // 86_400_000
        days = [_day(d * 86_400) for d in range(first, last + 1)]

    opportunities, dependence = {}, {}
    for design in windows.DESIGNS:
        for model in frozen.MODELS:
            got = fillable[(design, model)]
            first_day: dict = {}
            per_cluster = collections.Counter(s['event_id'] for s in got)
            for s in sorted(got, key=lambda s: s['t']):
                first_day.setdefault(s['event_id'], _day(s['t'] / 1000))
            daily = collections.Counter(first_day.values())
            opportunities[f'{design}|{model}'] = {
                'fillable_candidates': len(got), 'markets': len({s['cid'] for s in got}), 'event_clusters': len(per_cluster),
                'new_clusters_per_day': len(first_day) / len(days) if days else None, 'by_day': {d: daily[d] for d in days}}
            n = np.array(list(per_cluster.values()), float)
            dependence[f'{design}|{model}'] = {
                'candidates_per_cluster': float(n.mean()) if len(n) else None,
                'effective_clusters': float(n.sum() ** 2 / (n ** 2).sum()) if len(n) else 0.0,
                'largest_cluster_share': float(n.max() / n.sum()) if len(n) else None}
    overlap = {}
    for model in frozen.MODELS:
        every = {s['event_id'] for s in fillable[('continuous', model)]}
        for design in ('daily_calendar', 'daily_window', 'periodic'):
            here = {s['event_id'] for s in fillable[(design, model)]}
            overlap[f'{model}|{design}'] = {'also_found_continuously': len(here & every), 'only_this_design': len(here - every),
                                            'only_continuous': len(every - here)}
    frequency = {}
    for model in frozen.MODELS:                                        # H1: descriptive, its sign is partly built in
        here = opportunities[f'continuous|{model}']['by_day']
        for design in ('daily_calendar', 'daily_window', 'periodic'):
            there = opportunities[f'{design}|{model}']['by_day']
            frequency[f'{model}|continuous-minus-{design}'] = bootstrap(_difference(here, there))

    results, comparisons, coverage, tests, enough = {}, {}, {}, {}, {}
    for population in ('all', 'replay_like'):
        for model in frozen.MODELS:
            for arm in accounts.ARMS:
                got = {d: _pnl(positions[accounts.key(population, d, model, arm)], proofs, now_s) for d in windows.DESIGNS}
                for design in windows.DESIGNS:
                    name = accounts.key(population, design, model, arm)
                    held = positions[name]
                    results[name] = {'positions': len(held), 'settled': got[design][2],
                                     'net_usd': {f'fees_x{m:g}': sum(_pnl(held, proofs, now_s, m)[0].values()) for m in FEE_STRESS}}
                for design in ('daily_calendar', 'daily_window', 'periodic'):
                    comparisons[f'{population}|{model}|{arm}|continuous-minus-{design}'] = _both(got['continuous'], got[design])
                if (population, arm) == PRIMARY:
                    events, dates, settled = got['continuous']
                    enough[model] = {'settled_positions': settled, 'event_clusters': len(events), 'end_dates': len(dates)}
                    tests[f'H2|{model}'] = comparisons[f'{population}|{model}|{arm}|continuous-minus-daily_window']['p_conservative']
                    tests[f'H3|{model}'] = _both(got['continuous'], ({}, {}))['p_conservative']
    for design in windows.DESIGNS:                                     # coverage: same design, wider against narrower population
        for model in frozen.MODELS:
            wide, narrow = (_pnl(positions[accounts.key(p, design, model, 'reference')], proofs, now_s) for p in ('all', 'replay_like'))
            coverage[f'{design}|{model}|all-minus-replay_like'] = _both(wide, narrow)
    met = {m: all(v[k] >= MINIMUM[k] for k in MINIMUM) for m, v in enough.items()}
    passed = holm({k: (v if met[k.split('|')[1]] else None) for k, v in tests.items()})
    return {'days': len(days), 'opportunities': opportunities, 'overlap': overlap, 'dependence': dependence,
            'frequency_descriptive': frequency, 'coverage_descriptive': coverage, 'accounts': results, 'comparisons': comparisons,
            'minimum_sample': {m: enough[m] | {'met': met[m]} for m in enough}, 'tests_p': tests, 'holm_passed': passed,
            'verdict': {k: ('supported' if passed[k] else 'not supported' if met[k.split('|')[1]] else 'insufficient sample')
                        for k in tests}}
