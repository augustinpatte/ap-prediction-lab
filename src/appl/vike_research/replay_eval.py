"""The registered statistics of VIKE-REPLAY-1, computed once, at the evaluation points fixed in amendment REPLAY-1-A5.

Before a point is reached nothing is computed and no outcome is requested for rows that no account holds. Each result file is
written once. Verdicts are read from the stored p-values with Holm over the family of two.
"""
from __future__ import annotations

import collections
import json
import time

import numpy as np
import polars as pl

from ..calibration.stats import ratio_summary
from ..em2.evaluate import holm
from ..validation import replay_outcomes
from . import ROOT, economics, models, replay, store
from .evaluation import B, SEED, clean, paired

RESULTS = ROOT / 'reports/vike_replay_results'                 # aggregates only
R_W_POSITIONS, R_W_DATES, R_C_EVENTS, GRACE = 200, 30, 100, 14 * 86_400
PRIMARY = 'weather|EM1|reference'
BAND = (0.05, 0.15)


def replayed(records: list) -> list:
    return [r for r in records if r['verdict'] == 'replay']


def campaign_over(records: list, now: float) -> bool:
    return bool(records and records[-1]['instant'] >= replay.last_instant()) or now > replay.last_instant() + 2 * replay.DAY


def culture_rows(records: list) -> list:
    return [r for rec in replayed(records) for r in rec['rows']
            if r['study'] == 'culture' and r['scored'] and r.get('p:C1') is not None]


def r_w_points(records: list):
    """(T, cohort positions) for every instant at which the counts are met. Counts only: no outcome is looked at."""
    cohort: list = []
    for rec in replayed(records):
        cohort = cohort + rec['positions'].get(PRIMARY, [])
        if len(cohort) >= R_W_POSITIONS and len({p['t'] for p in cohort}) >= R_W_DATES:
            yield rec['instant'], cohort


def r_c_points(records: list):
    cohort: list = []
    for rec in replayed(records):
        cohort = cohort + [r for r in culture_rows([rec])]
        if len({r['event_id'] for r in cohort}) >= R_C_EVENTS:
            yield rec['instant'], cohort


def ready_r_w(records: list, proof: dict, now: float):
    for t, cohort in r_w_points(records):
        done = [p for p in (replay.settled(p, proof) for p in cohort) if p['payoff'] is not None]
        if len(done) == len(cohort) or (now - t >= GRACE and len(done) >= R_W_POSITIONS and len({p['t'] for p in done}) >= R_W_DATES):
            return t, cohort
    return None


def ready_r_c(records: list, proof: dict, now: float):
    for t, cohort in r_c_points(records):
        known = replay_outcomes.first_token_outcomes(proof, cohort)
        missing = [r for r in cohort if r['cid'].lower() not in proof]
        groups = {r['event_id'] for r in cohort if r['cid'] in known}
        if len(groups) >= R_C_EVENTS and (not missing or now - max(r['end_ts'] for r in cohort) >= GRACE):
            return t, cohort
    return None


# --- statistics ----------------------------------------------------------------------------------------------------------------
def frame_of(rows: list, outcomes: dict) -> pl.DataFrame:
    cols = ['cid', 'event_id', 't', 'p'] + [f'p:{m}' for m in ('W1', 'C1', 'EM1', 'EM2-MF-0')]
    data = {c: [r.get(c) for r in rows] for c in cols}
    data['y'] = [outcomes[r['cid']][0] if r['cid'] in outcomes else None for r in rows]
    return pl.DataFrame(data, schema={c: (pl.String if c in ('cid', 'event_id') else pl.Int64 if c == 't' else pl.Float64) for c in data})


def calibration_band(d: pl.DataFrame) -> dict:
    """Observed frequency of ranges priced 5 to 15 cents (amendment A8). Weights 1/(markets of the event at the instant)."""
    if not d.height:
        return {'rows': 0}
    w, p, y = models.weights(d), models.column(d, 'p'), models.column(d, 'y')
    m = (p >= BAND[0]) & (p < BAND[1]) & np.isfinite(y)
    if not m.any():
        return {'band': list(BAND), 'rows': 0}
    events, t = d['event_id'].to_numpy()[m], d['t'].to_numpy()[m]
    out = {'band': list(BAND), 'rows': int(m.sum()), 'events': int(len(np.unique(events))), 'dates': int(len(np.unique(t))),
           'mean_price': float(np.average(p[m], weights=w[m])), 'observed_frequency': float(np.average(y[m], weights=w[m]))}
    for name, values in (('observed_frequency', y[m]), ('observed_minus_price', y[m] - p[m])):
        for unit, clusters in (('events', events), ('dates', t)):
            r = ratio_summary(values, w[m], clusters, B, SEED)
            out[f'{name}_95_by_{unit}'] = [r['lo'], r['hi']]
    out['observed_minus_price'] = out['observed_frequency'] - out['mean_price']
    return out


def account_summary(positions: list, significance: bool) -> dict:
    out = economics.summary(positions)
    if not significance:                 # secondary accounts are described, not tested
        out.pop('p_two_sided', None)
    return out


def by_date(positions: list) -> dict:
    pnl = np.array([p['shares'] * p['payoff'] - p['cost'] for p in positions])
    cost = np.array([p['cost'] for p in positions])
    r = ratio_summary(pnl / cost, cost, np.array([p['t'] for p in positions]), B, SEED)
    return {'return_per_dollar': r['est'], 'date_block_95': [r['lo'], r['hi']], 'p': r['p'], 'decision_dates': r['n_clusters']}


def compute_r_w(records: list, t_end: int, cohort: list, proof: dict) -> dict:
    done = [p for p in (replay.settled(p, proof) for p in cohort) if p['payoff'] is not None]
    lost = [p | {'payoff': 0.0} for p in (replay.settled(p, proof) for p in cohort) if p['payoff'] is None]
    rows = [r for rec in replayed(records) if rec['instant'] <= t_end for r in rec['rows'] if r['study'] == 'weather' and r['scored']]
    outcomes = replay_outcomes.first_token_outcomes(proof, rows)
    d = frame_of(rows, outcomes)
    common = d.filter(pl.col('p:EM1').is_not_null() & pl.col('p:EM2-MF-0').is_not_null() & pl.col('p').is_not_null() & pl.col('y').is_not_null())
    accounts = replay.accounts([r for r in records if r['instant'] <= t_end])
    secondary = {k: account_summary([p for p in (replay.settled(p, proof) for p in v) if p['payoff'] is not None], False)
                 for k, v in accounts.items() if k.startswith('weather|') and k != PRIMARY}
    return {'hypothesis': 'R_W', 'T': t_end, 'T_date': str(replay.day_of(t_end)), 'positions': len(cohort), 'settled': len(done),
            'unsettled': len(lost), 'primary': by_date(done), 'primary_if_unsettled_all_lost': by_date(done + lost) if lost else None,
            'reference_account': account_summary(done, False), 'secondary_accounts': secondary,
            'predictive_rows': {'scored': len(rows), 'with_binary_outcome': len(outcomes)},
            'same_rows_EM1_EM2_market': {'EM1_vs_market': paired(common, 'EM1'), 'EM2-MF-0_vs_market': paired(common, 'EM2-MF-0'),
                                         'EM1_vs_EM2-MF-0': paired(common, 'EM1', 'p:EM2-MF-0')} if common.height else {'rows': 0},
            'W1_vs_market_descriptive': paired(d, 'W1') if d.height else {'rows': 0},
            'band_5_to_15_cents': calibration_band(d)}


def compute_r_c(records: list, t_end: int, cohort: list, proof: dict) -> dict:
    outcomes = replay_outcomes.first_token_outcomes(proof, cohort)
    d = frame_of(cohort, outcomes)
    accounts = replay.accounts([r for r in records if r['instant'] <= t_end])
    return {'hypothesis': 'R_C', 'T': t_end, 'T_date': str(replay.day_of(t_end)), 'rows': len(cohort),
            'rows_with_binary_outcome': int(d['y'].is_not_null().sum()),
            'events': int(d.filter(pl.col('y').is_not_null())['event_id'].n_unique()),
            'C1_vs_market': paired(d, 'C1'), 'EM1_vs_market_descriptive': paired(d, 'EM1'),
            'EM2-MF-0_vs_market_descriptive': paired(d, 'EM2-MF-0'),
            'accounts': {k: account_summary([p for p in (replay.settled(p, proof) for p in v) if p['payoff'] is not None], False)
                         for k, v in accounts.items() if k.startswith('culture|')}}


def p_value(result: dict) -> float:
    p = result['primary']['p'] if result['hypothesis'] == 'R_W' else result['C1_vs_market']['log_loss']['p']
    return 1.0 if p is None else p


def conditions_met(result: dict) -> bool:
    """The registered requirements apart from the multiplicity-adjusted p-value."""
    if result.get('hypothesis') == 'R_W':
        m = result['primary']
        return bool(m['return_per_dollar'] > 0 and m['date_block_95'][0] > 0)
    m = result['C1_vs_market']['log_loss']
    return bool(m['difference'] < 0 and m['date_blocks']['hi'] < 0 and all(h is not None and h < 0 for h in m['halves']))


def verdicts() -> dict:
    stored = {name: json.loads((RESULTS / f'{name}.json').read_text()) for name in ('R_W', 'R_C') if (RESULTS / f'{name}.json').exists()}
    adjusted = holm({name: p_value(stored[name]) if name in stored and 'shortfall' not in stored[name] else 1.0 for name in ('R_W', 'R_C')})
    out = {}
    for name in ('R_W', 'R_C'):
        if name not in stored:
            out[name] = {'status': 'not yet evaluated'}
        elif 'shortfall' in stored[name]:
            out[name] = {'status': 'SHORTFALL, not tested'} | stored[name]['shortfall']
        else:
            ok = adjusted[name] < 0.05 and conditions_met(stored[name])
            out[name] = {'status': 'DEMONSTRATED' if ok else 'NOT_DEMONSTRATED', 'holm_p': adjusted[name]}
    return out


def write(name: str, result: dict) -> None:
    store.write_once(RESULTS / f'{name}.json', clean(result))
    replay.registry({'stage': 'evaluate', 'hypothesis': name, 'T': result.get('T'), 'shortfall': result.get('shortfall')})


def run_due(vike, now: float | None = None, progress=print) -> dict:
    """Evaluate what has reached its point and has not been evaluated. Needs every outcome request to have gone through."""
    now = now or time.time()
    records = store.journals(replay.DIR)
    out = {}
    for name, points, ready, compute, study in (('R_W', r_w_points, ready_r_w, compute_r_w, 'weather'),
                                                ('R_C', r_c_points, ready_r_c, compute_r_c, 'culture')):
        if (RESULTS / f'{name}.json').exists():
            out[name] = 'already evaluated'
            continue
        first = next(points(records), None)
        if first is None:
            if campaign_over(records, now):
                counts = ({'positions': sum(len(r['positions'].get(PRIMARY, [])) for r in replayed(records)),
                           'decision_dates': sum(bool(r['positions'].get(PRIMARY)) for r in replayed(records))} if name == 'R_W'
                          else {'event_groups': len(collections.Counter(r['event_id'] for r in culture_rows(records)))})
                write(name, {'hypothesis': name, 'shortfall': counts})
                out[name] = 'shortfall reported'
            else:
                out[name] = 'evaluation point not reached'
            continue
        # The counts are met: now, and only now, ask for the outcomes the registered statistics need.
        latest_point = max(t for t, _ in points(records))
        rows = {r['cid']: r for rec in replayed(records) if rec['instant'] <= latest_point for r in rec['rows']
                if r['study'] == study and r['scored']}
        got = replay.verify_conditions(vike, {c: ((r['token_a'], r['token_b']), r['end_ts']) for c, r in rows.items()}, now, progress)
        proof = replay.proofs()
        point = ready(records, proof, now)
        if point is None or not got['complete']:
            out[name] = 'waiting for settlements'
            continue
        t_end, cohort = point
        unresolved = [r for r in rows.values() if r['t'] <= t_end and r['cid'].lower() not in proof]
        if name == 'R_W' and unresolved and now - t_end < GRACE:
            out[name] = 'waiting for settlements of scored rows'
            continue
        write(name, compute(records, t_end, cohort, proof))
        out[name] = 'evaluated'
    return out
