"""HYPOTHETICAL spread-based sensitivity. Trade-derived prices plus an assumed half-spread: no quote, no depth, no verified fill.

The acquisition rule is EM1's, unchanged (em2.economics.decide). A model takes at most one position per market: its first
accepted instant. Accounts are the replay's sizing function over a chronological pass, with capital returned at close + 2 days.
"""
from __future__ import annotations

import hashlib

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..config import Config
from ..em1_paper.engine import RATES
from ..em2 import data as D
from ..em2 import economics as E
from ..em2.common import clean, jdump
from ..vike_research import economics as VE
from ..vike_research import replay
from . import OUT, STATE
from . import data as H
from . import model as M

SCENARIOS = {
    'base': (0.01, 1.0, 600, 100), 'spread_2c': (0.02, 1.0, 600, 100), 'spread_5c': (0.05, 1.0, 600, 100),
    'spread_10c_vike_median': (0.10, 1.0, 600, 100), 'spread_v3_bands': (E.MEASURED_BANDS, 1.0, 600, 100),
    'fees_x2': (0.01, 2.0, 600, 100), 'delayed_1h': (0.01, 1.0, 3600, 100), 'thin_20_shares': (0.01, 1.0, 600, 20),
}
STEP = {'m': 300, 'h': 3600, 'd': 86400}
SETTLEMENT_LAG_S = 2 * 86400
CAPITAL = VE.CAPITAL
GROUP_CAP = 0.10
CONTINUOUS_MODELS = ('CT-A', 'CT-B', 'CT-C', 'CT-D', 'S0')
EXACT_MODELS = ('CT-A', 'CT-B', 'CT-C', 'CT-D', 'S0', 'EM1-WF', 'EM2-MF-0', 'C1-WF')


def entry_prices(pred: pl.DataFrame, stores: dict, latency: int) -> np.ndarray:
    """First grid price at or after instant + latency, at most one step of that grid later, before the market closed."""
    out = np.full(pred.height, np.nan)
    for i, (cid, ds, t, closed) in enumerate(zip(pred['cid'], pred['dataset'], pred['t'], pred['closed_ts'])):
        series = stores[ds].get(cid)
        for kind in ('m', 'h', 'd'):
            s = series.get(kind)
            if s is None:
                continue
            j = int(np.searchsorted(s[0], t + latency, side='left'))
            if j < len(s[0]) and s[0][j] - (t + latency) <= STEP[kind] and s[0][j] < closed:
                out[i] = s[1][j]
                break
    return out


def first_positions(decisions: pl.DataFrame) -> pl.DataFrame:
    """The first accepted instant of each market."""
    return (decisions.filter(pl.col('reason') == 'accepted').sort(['t', 'cid', 'horizon'])
            .unique('cid', keep='first', maintain_order=True))


def simulate(positions: pl.DataFrame, categories: dict, fee_mult: float, max_shares: float, arm: str) -> tuple[list, list]:
    """(taken, equity curve) of one USD 1,000 account going through the opportunities in time order."""
    rows = sorted(positions.iter_rows(named=True),
                  key=lambda r: (r['t'], hashlib.sha256(r['cid'].encode()).hexdigest()))
    held, taken, equity, curve = [], [], CAPITAL, []

    def release(now):
        nonlocal equity
        due = sorted((p for p in held if p['free_at'] < now), key=lambda p: (p['free_at'], p['cid']))
        for p in due:
            held.remove(p)
            equity += p['shares'] * p['z'] - p['cost']
            curve.append((p['free_at'], equity))

    for r in rows:
        release(r['t'])
        category = categories[r['cid']]
        signal = {'status': 'fillable', 'cid': r['cid'], 'side': 'A', 'event_id': r['event_id'], 'price': r['ask'],
                  'rate': fee_mult * RATES[category], 'size': max_shares}
        got = replay.open_positions([signal], arm, held, equity)
        if not got:
            continue
        group = f"{category}:{r['E'] // 86400}"
        if sum(p['cost'] for p in held if p['group'] == group) + got[0]['cost'] > GROUP_CAP * CAPITAL + 1e-9:
            continue
        pos = got[0] | {'z': r['z'], 'group': group, 'category': category, 't': r['t'], 'free_at': r['closed_ts'] + SETTLEMENT_LAG_S,
                        'hold_days': (r['closed_ts'] - r['t']) / 86400}
        held.append(pos)
        taken.append(pos)
    release(float('inf'))
    return taken, curve


def account_metrics(taken: list, curve: list, start: int, end: int) -> dict:
    if not taken:
        return {'positions': 0, 'net_pnl': 0.0, 'return_on_initial_capital': 0.0}
    cost = np.array([p['cost'] for p in taken])
    pnl = np.array([p['shares'] * p['z'] - p['cost'] for p in taken])
    events = np.array([p['event_id'] for p in taken])
    equity = np.array([CAPITAL] + [v for _, v in curve])
    peak = np.maximum.accumulate(equity)
    steps = sorted([(p['t'], p['cost'], 0.0) for p in taken]
                   + [(p['free_at'], -p['cost'], p['shares'] * p['z'] - p['cost']) for p in taken])
    committed = eq = 0.0
    eq, last, area = CAPITAL, start, 0.0
    for when, delta, gain in steps:
        area += (committed / eq) * max(0.0, min(when, end) - last)
        last = max(last, min(when, end))
        committed += delta
        eq += gain
    area += (committed / eq) * max(0.0, end - last)
    by_event = {}
    for e, g in zip(events, pnl):
        by_event[e] = by_event.get(e, 0.0) + float(g)
    winners = sorted(by_event, key=lambda e: (-by_event[e], e))
    share = lambda key: max(sum(p['cost'] for p in taken if p[key] == v) for v in {p[key] for p in taken}) / float(cost.sum())
    r = ratio_summary(pnl / cost, cost, events, 2000, 20261207)
    out = {'positions': len(taken), 'events': int(len(set(events))), 'deployed': float(cost.sum()), 'net_pnl': float(pnl.sum()),
           'net_per_dollar_deployed': float(pnl.sum() / cost.sum()), 'net_per_dollar_interval': [r['lo'], r['hi']],
           'return_on_initial_capital': float(pnl.sum() / CAPITAL), 'max_drawdown': float(np.max((peak - equity) / peak)),
           'capital_utilization': float(area / (end - start)), 'holding_days_median': float(np.median([p['hold_days'] for p in taken])),
           'win_rate': float(np.mean([p['z'] for p in taken])),
           'breakeven_win_rate': float(np.mean([p['cost'] / p['shares'] for p in taken])),
           'largest_event_share_of_cost': share('event_id'), 'largest_category_share_of_cost': share('category')}
    for k in (1, 5):
        keep = ~np.isin(events, winners[:k])
        out[f'without_top{k}_events'] = {'net_pnl': float(pnl[keep].sum()),
                                         'net_per_dollar': float(pnl[keep].sum() / cost[keep].sum()) if keep.any() else None}
    return out


def study(pred: pl.DataFrame, models: tuple, stores: dict, label: str, progress=print) -> dict:
    categories = dict(zip(pred['cid'].to_list(), pred['category'].to_list()))
    entries = {lat: entry_prices(pred, stores, lat) for lat in sorted({s[2] for s in SCENARIOS.values()})}
    start, end = int(pred['t'].min()), D.HOLDOUT_FLOOR_TS
    out = {}
    for model in models:
        out[model] = {}
        for name, (half, fee, latency, max_shares) in SCENARIOS.items():
            decisions = E.decide(pred, model, entries[latency], half, fee)
            pos = first_positions(decisions)
            unit = E.summary(pos, detail=name == 'base')
            row = {'instants_evaluated': decisions.height, 'per_share': unit}
            for arm in replay.ARMS:
                row[arm] = account_metrics(*simulate(pos, categories, fee, max_shares, arm), start, end)
            out[model][name] = row
        progress(f'{label}: {model} done')
    return out


def economic_gate(results: dict) -> dict:
    out = {}
    for model, r in results.items():
        base = r['base']['per_share']
        ev = base.get('net_per_dollar_event_weighted') or {}
        without = (base.get('without_top5_events') or {}).get('net_per_dollar')
        out[model] = bool(base.get('acquisitions') and ev.get('lo') is not None and ev['lo'] > 0
                          and (r['fees_x2']['per_share'].get('net_per_dollar') or -1) > 0
                          and (r['spread_2c']['per_share'].get('net_per_dollar') or -1) > 0
                          and without is not None and without > 0)
    return out


def run(cfg: Config) -> dict:
    stores = {d: D.SeriesStore(cfg, d) for d in D.DATASETS}
    cont = pl.read_parquet(STATE / 'predictions_base.parquet')
    exact = pl.read_parquet(STATE / 'predictions_exact.parquet').filter(~pl.col('is_sport'))
    continuous = study(cont, CONTINUOUS_MODELS, stores, 'continuous')
    at_horizons = study(exact, EXACT_MODELS, stores, 'exact horizons')
    out = {'id': 'CONTINUOUS-3 economic sensitivity', 'label': 'HYPOTHETICAL: trade-derived prices and assumed spreads. No verified fill.',
           'scenarios': {k: {'half_spread': 'measured V3 bands' if isinstance(v[0], tuple) else v[0], 'fee_multiplier': v[1],
                             'latency_s': v[2], 'max_shares': v[3]} for k, v in SCENARIOS.items()},
           'continuous_instants': continuous, 'exact_horizons': at_horizons,
           'G6': {'continuous_instants': economic_gate(continuous), 'exact_horizons': economic_gate(at_horizons)}}
    jdump(OUT / 'economic_results.json', clean(out))
    return {'G6': out['G6'], 'base': {m: {k: continuous[m]['base']['per_share'].get(k) for k in ('acquisitions', 'net_per_dollar')}
                                      for m in CONTINUOUS_MODELS}}
