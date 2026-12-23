"""The registered evaluation of CONTINUOUS-4, computed once, when due (config/preregistration_continuous_4.yaml).

Until then no predictive score exists. Outcomes come only from verified on-chain proofs (validation.replay_outcomes). The result
files hold aggregates only and are never overwritten.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl
from scipy import stats as sps

from ..calibration.stats import ratio_summary
from ..em2 import model as EM
from ..em2.evaluate import holm, losses
from ..horizon.data import BIN_EDGES_H, BINS
from ..validation import replay_outcomes
from ..vike_research.evaluation import B, SEED, clean
from . import ACCOUNTS, ARMS, BAND, PREDICTIVE, REPORTS, SAMPLES, STUDIES, accounts, runner, status

NOT_BEFORE = datetime(2027, 2, 19, tzinfo=timezone.utc).timestamp()
ANYWAY = datetime(2027, 3, 22, tzinfo=timezone.utc).timestamp()
SETTLE_WAIT_S = 7 * 86_400
CONSENSUS_EDGES = (0.5, 0.6, 0.75, 0.9, 0.99, 1.0000001)
MIN_PREDICTIVE, MIN_PREDICTIVE_BAND = (100, 20), (50, 10)            # events, decision dates
MIN_ECONOMIC = {'positions': 30, 'events': 20, 'dates': 10, 'winning_events': 5, 'losing_events': 5}
MIN_ECONOMIC_BAND = {'events': 20, 'dates': 10}


def due(campaign, state: Path, now: float) -> bool:
    if (REPORTS_FOR(state) / 'final_evaluation.json').exists() or not runner.journals(state):
        return False
    results = campaign.root / 'reports/vike_replay_results'
    both = (results / 'R_W.json').exists() and (results / 'R_C.json').exists()
    return now >= ANYWAY or (now >= NOT_BEFORE and both)


def REPORTS_FOR(state: Path) -> Path:
    from . import STATE
    return REPORTS if state == STATE else state / 'reports'


def scored_rows(records: list) -> list:
    return [r for rec in records for r in rec.get('rows', []) if r.get('scored')]


def outcome_frame(rows: list, proof: dict) -> tuple[pl.DataFrame, int]:
    """Scored rows with a verified binary outcome, and the number of markets left without one."""
    outcomes = replay_outcomes.first_token_outcomes(proof, rows)
    have = [r | {'y': outcomes[r['cid']][0]} for r in rows if r['cid'] in outcomes]
    unresolved = len({r['cid'] for r in rows} - set(outcomes))
    return (pl.DataFrame(have, infer_schema_length=None) if have else pl.DataFrame()), unresolved


def _column(d: pl.DataFrame, name: str) -> np.ndarray:
    return d[name].cast(pl.Float64).fill_null(float('nan')).to_numpy() if name in d.columns else np.full(d.height, np.nan)


def _weights(d: pl.DataFrame) -> np.ndarray:
    return d.select((1.0 / pl.len().over(['event_id', 't'])).alias('w'))['w'].to_numpy()


def compare(d: pl.DataFrame, column: str, base: str = 'p') -> dict:
    """Loss of `column` minus loss of `base` (negative favours the model), events, dates and families resampled."""
    if not d.height:
        return {'rows': 0, 'events': 0, 'decision_dates': 0}
    pm, pb = _column(d, column), _column(d, base)
    ok = np.isfinite(pm) & np.isfinite(pb)
    if not ok.any():
        return {'rows': 0, 'events': 0, 'decision_dates': 0}
    s = d.filter(pl.Series(ok))
    y, w = _column(s, 'y'), _weights(s)
    clusters = {'event': s['event_id'].to_numpy(), 'date': s['t'].to_numpy(), 'family': s['family'].to_numpy()}
    out = {'rows': s.height, 'events': s['event_id'].n_unique(), 'decision_dates': s['t'].n_unique()}
    lm, lb = losses(pm[ok], y), losses(pb[ok], y)
    for metric in ('log_loss', 'brier'):
        diff = lm[metric] - lb[metric]
        out[metric] = {'model': float(np.sum(w * lm[metric]) / w.sum()), 'base': float(np.sum(w * lb[metric]) / w.sum()),
                       'difference': float(np.sum(w * diff) / w.sum())}
        for name, cl in clusters.items():
            r = ratio_summary(diff, w, cl, B, SEED)
            out[metric][name] = {k: r[k] for k in ('lo', 'hi', 'p', 'n_clusters')}
    return out


def calibration_line(d: pl.DataFrame, column: str) -> dict:
    """Weighted logistic regression of the outcome on logit(prediction). Perfect: intercept 0, slope 1."""
    if not d.height:
        return {'rows': 0}
    p = _column(d, column)
    ok = np.isfinite(p)
    if ok.sum() < 50:
        return {'rows': int(ok.sum())}
    s = d.filter(pl.Series(ok))
    x = np.log(np.clip(p[ok], 0.001, 0.999) / (1 - np.clip(p[ok], 0.001, 0.999)))
    Z = np.column_stack([np.ones_like(x), x])
    beta = EM.newton(Z, np.zeros_like(x), _column(s, 'y'), _weights(s), np.array([1e-9, 1e-9]))
    return {'rows': int(ok.sum()), 'intercept': float(beta[0]), 'slope': float(beta[1])}


def predictive(d: pl.DataFrame, minimum: tuple) -> dict:
    """The registered family on frame `d` (both studies), with its Holm correction and verdicts."""
    out, ps = {}, {}
    for study in STUDIES:
        part = d.filter(pl.col('study') == study) if d.height else d
        for model in PREDICTIVE[study]:
            key = f'{study}|{model}'
            out[key] = compare(part, f'p:{model}')
            if model != 'CT-E':                       # the family keeps its registered size: no rows counts as p = 1
                ps[key] = out[key]['log_loss']['event']['p'] if out[key]['rows'] else 1.0
    corrected = holm({k: (p if np.isfinite(p) else 1.0) for k, p in ps.items()})
    for key, r in out.items():
        if key.endswith('|CT-E'):
            r['verdict'] = 'secondary: no verdict'
            continue
        if not r['rows'] or r['events'] < minimum[0] or r['decision_dates'] < minimum[1]:
            r['verdict'] = 'insufficient'
            continue
        ll = r['log_loss']
        r['holm_p'] = corrected[key]
        r['verdict'] = 'passes' if (corrected[key] < 0.05 and ll['difference'] < 0 and ll['date']['hi'] < 0
                                    and ll['family']['hi'] < 0) else 'not demonstrated'
    return out


def settled_positions(positions: list, proof: dict) -> list:
    from ..vike_research import replay
    return [p for p in (replay.settled(x, proof) for x in positions) if p['payoff'] is not None]


def _net(done: list, fee: float = 1.0, worse: float = 0.0) -> tuple[np.ndarray, np.ndarray]:
    pairs = [accounts.pnl(p, fee, worse) for p in done]
    return np.array([a for a, _ in pairs]), np.array([b for _, b in pairs])


def per_event(done: list) -> dict:
    out: dict = {}
    for p, net in zip(done, _net(done)[0]):
        out[p['event_id']] = out.get(p['event_id'], 0.0) + float(net)
    return out


def money_test(done: list) -> dict:
    if not done:
        return {'positions': 0, 'events': 0, 'decision_dates': 0}
    net, cost = _net(done)
    events, dates = np.array([p['event_id'] for p in done]), np.array([p['t'] for p in done])
    r, by_date = ratio_summary(net / cost, cost, events, B, SEED), ratio_summary(net / cost, cost, dates, B, SEED)
    gains = per_event(done)
    keep = ~np.isin(events, sorted(gains, key=lambda e: (-gains[e], e))[:5])
    stressed = {k: float(_net(done, *v)[0].sum()) for k, v in accounts.STRESS.items()}
    return {'positions': len(done), 'events': len(gains), 'decision_dates': int(len(np.unique(dates))),
            'winning_events': sum(v > 0 for v in gains.values()), 'losing_events': sum(v < 0 for v in gains.values()),
            'return_per_dollar': float(net.sum() / cost.sum()), 'interval_by_event': [r['lo'], r['hi']], 'p': r['p'],
            'interval_by_date': [by_date['lo'], by_date['hi']], 'stress_net_usd': stressed,
            'without_5_best_events': float(net[keep].sum()) if keep.any() else None}


def economic(books: dict, proof: dict) -> dict:
    out, ps = {}, {}
    for study in STUDIES:
        for model in ACCOUNTS[study]:
            if model == 'B0':
                continue
            key = f'{study}|{model}'
            out[key] = money_test(settled_positions(books[f'{key}|reference|full'], proof))
            ps[key] = out[key]['p'] if out[key]['positions'] else 1.0
    corrected = holm({k: (p if np.isfinite(p) else 1.0) for k, p in ps.items()})
    for key, r in out.items():
        need = MIN_ECONOMIC
        if (r['positions'] < need['positions'] or r['events'] < need['events'] or r['decision_dates'] < need['dates']
                or r['winning_events'] < need['winning_events'] or r['losing_events'] < need['losing_events']):
            r['verdict'] = 'insufficient'
            continue
        r['holm_p'] = corrected[key]
        r['verdict'] = 'passes' if (corrected[key] < 0.05 and r['return_per_dollar'] > 0 and r['interval_by_event'][0] > 0
                                    and r['interval_by_date'][0] > 0 and r['stress_net_usd']['fees_x2'] > 0
                                    and r['stress_net_usd']['price_plus_1c'] > 0 and r['without_5_best_events'] is not None
                                    and r['without_5_best_events'] > 0) else 'not demonstrated'
    return out


def band_economic(books: dict, proof: dict) -> dict:
    """Consensus 90-99%: exact one-sided binomial on one position an event (the first), against the mean break-even price."""
    out, ps = {}, {}
    for study in STUDIES:
        for model in ACCOUNTS[study]:
            if model == 'B0':
                continue
            key = f'{study}|{model}'
            done = [p for p in settled_positions(books[f'{key}|reference|full'], proof)
                    if BAND[0] - 1e-12 <= p['consensus'] <= BAND[1] + 1e-12]
            r = money_test(done)
            first: dict = {}
            for p in sorted(done, key=lambda p: (p['t'], p['cid'])):
                first.setdefault(p['event_id'], p)
            if first:
                wins = sum(p['payoff'] >= 0.5 for p in first.values())
                q = float(np.mean([p['cost'] / p['shares'] for p in first.values()]))
                r |= {'independent_events': len(first), 'wins': wins, 'win_rate': wins / len(first), 'break_even': q,
                      'p_binomial': float(sps.binomtest(wins, len(first), min(q, 1.0), alternative='greater').pvalue)}
            ps[key] = r.get('p_binomial', 1.0)
            out[key] = r
    corrected = holm({k: (p if np.isfinite(p) else 1.0) for k, p in ps.items()})
    for key, r in out.items():
        if r['events'] < MIN_ECONOMIC_BAND['events'] or r['decision_dates'] < MIN_ECONOMIC_BAND['dates']:
            r['verdict'] = 'insufficient'
            continue
        r['holm_p'] = corrected[key]
        r['verdict'] = 'worth a new study' if (corrected[key] < 0.05 and r['return_per_dollar'] > 0
                                               and r['stress_net_usd']['price_plus_1c'] > 0
                                               and r['stress_net_usd']['fees_x2'] > 0) else 'not demonstrated'
    return out


def _segment_labels(d: pl.DataFrame) -> dict:
    consensus = np.maximum(_column(d, 'p'), 1 - _column(d, 'p'))
    c = np.clip(np.searchsorted(CONSENSUS_EDGES, consensus, side='right') - 1, 0, len(CONSENSUS_EDGES) - 2)
    u = np.clip(np.searchsorted(BIN_EDGES_H, _column(d, 'u'), side='right') - 1, 0, len(BINS) - 1)
    return {'consensus': [f'{CONSENSUS_EDGES[i]:.2f}-{min(CONSENSUS_EDGES[i + 1], 1):.2f}' for i in c], 'hours': [BINS[i] for i in u]}


def segments(d: pl.DataFrame) -> dict:
    """Point differences only: no interval, no p-value."""
    out: dict = {}
    if not d.height:
        return out
    for name, labels in _segment_labels(d).items():
        col = pl.Series('segment', labels)
        for value in sorted(set(labels)):
            part = d.filter(col == value)
            for study in STUDIES:
                sub = part.filter(pl.col('study') == study)
                for model in PREDICTIVE[study]:
                    got = compare(sub, f'p:{model}')
                    if got['rows']:
                        out.setdefault(name, {}).setdefault(value, {})[f'{study}|{model}'] = {
                            'rows': got['rows'], 'events': got['events'], 'log_loss_difference': got['log_loss']['difference'],
                            'brier_difference': got['brier']['difference']}
    return out


def mismatch(d: pl.DataFrame) -> dict:
    """Midpoint input against last-trade input, on rows where both predictions exist."""
    out = {}
    for study in STUDIES:
        part = d.filter(pl.col('study') == study) if d.height else d
        for model in PREDICTIVE[study]:
            if model == 'W1' or not part.height:
                continue
            a, b = _column(part, f'p:{model}'), _column(part, f'trade:p:{model}')
            ok = np.isfinite(a) & np.isfinite(b)
            if not ok.any():
                continue
            sub = part.filter(pl.Series(ok))
            y, w = _column(sub, 'y'), _weights(sub)
            la, lb = losses(a[ok], y), losses(b[ok], y)
            out[f'{study}|{model}'] = {'rows': int(ok.sum()), 'mean_abs_prediction_gap': float(np.mean(np.abs(a[ok] - b[ok]))),
                                       'log_loss_midpoint': float(np.sum(w * la['log_loss']) / w.sum()),
                                       'log_loss_last_trade': float(np.sum(w * lb['log_loss']) / w.sum())}
    return out


def compute(records: list, proof: dict, first: float, now: float) -> dict:
    d, unresolved = outcome_frame(scored_rows(records), proof)
    books = accounts.positions_of(records)
    matched = d.filter(pl.col('matched')) if d.height else d
    band = d.filter((pl.max_horizontal('p', 1 - pl.col('p')) >= BAND[0]) & (pl.max_horizontal('p', 1 - pl.col('p')) <= BAND[1])) \
        if d.height else d
    every = {f'{s}|{m}|{a}|{x}': accounts.account(books[f'{s}|{m}|{a}|{x}'], proof, first, now)
             for s in STUDIES for m in ACCOUNTS[s] for a in ARMS for x in SAMPLES}
    return clean({
        'id': 'CONTINUOUS-4 final evaluation', 'computed_utc': datetime.fromtimestamp(now, timezone.utc).isoformat(timespec='seconds'),
        'label': 'PROSPECTIVE SIMULATED research. No order, no real money, no verified fill.',
        'instants': {'decided': sum(r['verdict'] == 'decided' for r in records), 'missed': sum(r['verdict'] != 'decided' for r in records)},
        'scored_markets_without_a_verified_outcome': unresolved,
        'predictive': predictive(d, MIN_PREDICTIVE), 'predictive_matched': predictive(matched, MIN_PREDICTIVE),
        'predictive_band_90_99': predictive(band, MIN_PREDICTIVE_BAND),
        'calibration': {f'{s}|{m}': calibration_line(d.filter(pl.col('study') == s), 'p' if m == 'B0' else f'p:{m}')
                        for s in STUDIES for m in ('B0',) + PREDICTIVE[s]} if d.height else {},
        'economic': economic(books, proof), 'economic_band_90_99': band_economic(books, proof), 'accounts': every,
        'segments': segments(d), 'mismatch_midpoint_vs_last_trade': mismatch(d), 'inputs': status.inputs(records),
        'coverage': {k: dict(v) for k, v in status.funnels(records).items()}})


def render(result: dict) -> str:
    lines = ['# CONTINUOUS-4: registered evaluation', '', result['label'], '',
             f"Instants decided {result['instants']['decided']}, missed {result['instants']['missed']}; scored markets without a "
             f"verified outcome: {result['scored_markets_without_a_verified_outcome']}.", '']
    for title, key in (('Prediction against the market (log loss difference, negative is better)', 'predictive'),
                       ('Prediction, matched sample', 'predictive_matched'), ('Prediction, consensus 90-99%', 'predictive_band_90_99')):
        lines += [f'## {title}', '', '| Study and model | Events | Dates | Difference | Holm p | Verdict |', '|---|---:|---:|---:|---:|---|']
        for name, r in result[key].items():
            diff = r.get('log_loss', {}).get('difference')
            p = r.get('holm_p')
            lines.append(f"| {name} | {r['events']} | {r['decision_dates']} | {'' if diff is None else f'{diff:+.5f}'} | "
                         f"{'' if p is None else f'{p:.3f}'} | {r['verdict']} |")
        lines.append('')
    for title, key in (('Paper money (reference accounts)', 'economic'), ('Paper money, consensus 90-99%', 'economic_band_90_99')):
        lines += [f'## {title}', '', '| Study and model | Positions | Events | Per $ deployed | Holm p | Verdict |', '|---|---:|---:|---:|---:|---|']
        for name, r in result[key].items():
            x, p = r.get('return_per_dollar'), r.get('holm_p')
            lines.append(f"| {name} | {r['positions']} | {r['events']} | {'' if x is None else f'{100 * x:.1f}%'} | "
                         f"{'' if p is None else f'{p:.3f}'} | {r['verdict']} |")
        lines.append('')
    lines += ['A predictive pass is not an economic pass. Nothing here is a claim of profit. All other figures: final_evaluation.json.',
              '', 'Market data: (c) Vike (vike.io).']
    return '\n'.join(lines) + '\n'


def run_if_due(campaign, state: Path, now: float, session=None, progress=print) -> str:
    out_dir = REPORTS_FOR(state)
    if (out_dir / 'final_evaluation.json').exists():
        return 'already written'
    if not due(campaign, state, now):
        return 'not due (no predictive score is computed before it is)'
    records = runner.journals(state)
    rows = scored_rows(records)
    wanted = {r['cid']: (r['token_a'], r['token_b']) for r in rows}
    got = runner.verify(wanted, campaign, state, session, progress)
    became_due = now if now >= ANYWAY else NOT_BEFORE
    if not got['complete'] or (got['pending'] and now - became_due < SETTLE_WAIT_S):
        return f"due, waiting for settlements ({got['pending']} pending)"
    from . import gates
    result = compute(records, runner.merged_proofs(campaign, state), int(gates.registration()['first_instant_ts']), now)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / 'final_evaluation.md').write_text(render(result))
    (out_dir / 'final_evaluation.json').write_text(json.dumps(result, indent=1, sort_keys=True) + '\n')
    runner.registry(state, {'stage': 'final_evaluation', 'unresolved': result['scored_markets_without_a_verified_outcome']})
    return 'written'
