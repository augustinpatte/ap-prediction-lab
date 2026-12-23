"""The daily status report: accounts, coverage and inputs. No predictive score is computed here (see the registration)."""
from __future__ import annotations

import collections
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from ..vike_research import replay
from . import ACCOUNTS, ARMS, REPORTS, STATE, STUDIES, accounts, gates, runner
from .campaign import Campaign


def _utc(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d %H:%M UTC')


def money(x) -> str:
    return '' if x is None else f'{x:.2f}'


def ratio(x) -> str:
    return '' if x is None else f'{100 * x:.1f}%'


def inputs(records: list) -> dict:
    rows = [r for rec in records for r in rec.get('rows', []) if r.get('scored')]
    if not rows:
        return {}
    spread = np.array([r['ask'] - r['bid'] for r in rows])
    gap = np.array([abs(r['p'] - r['p_trade']) for r in rows if r.get('p_trade') is not None])
    depth = np.array([r['x_ask_size'] for r in rows if r.get('x_ask_size') is not None])
    out = {'scored_rows': len(rows), 'median_spread': float(np.median(spread)), 'p90_spread': float(np.quantile(spread, 0.9)),
           'share_with_execution_book': float(np.mean([r.get('x_ts') is not None for r in rows])),
           'median_top_ask_shares': float(np.median(depth)) if depth.size else None,
           'share_with_a_trade_in_8_days': len(gap) / len(rows), 'in_band_rows': sum(0.9 <= max(r['p'], 1 - r['p']) <= 0.99 for r in rows)}
    if gap.size:
        out |= {'midpoint_minus_last_trade_median': float(np.median(gap)), 'midpoint_minus_last_trade_p90': float(np.quantile(gap, 0.9)),
                'share_gap_over_2c': float(np.mean(gap > 0.02))}
    return out


def funnels(records: list) -> dict:
    out: dict = {}
    for rec in records:
        for key, f in rec.get('funnel', {}).items():
            got = out.setdefault(key, collections.Counter())
            got['scored'] += f['scored']
            got['predicted'] += f['predicted'] or 0
            got['accepted'] += f['accepted']
            got.update({f'status:{k}': v for k, v in f['status'].items()})
    return out


def build(campaign: Campaign, state: Path = STATE, now: float | None = None, run: dict | None = None) -> str:
    now = now or datetime.now(timezone.utc).timestamp()
    registration = gates.registration()
    first = int(registration['first_instant_ts'])
    records = runner.journals(state)
    decided = [r for r in records if r['verdict'] == 'decided']
    proof = runner.merged_proofs(campaign, state)
    positions = accounts.positions_of(records)
    lines = ['# CONTINUOUS-4: prospective paper comparison (simulated, no order exists)', '',
             f'Generated {_utc(now)}. Registered from {_utc(first)}; campaign ends {replay.day_of(replay.last_instant())}.',
             f'Instants decided: {len(decided)}; missed by the campaign: {len(records) - len(decided)}.']
    if records:
        last = records[-1]
        lines.append(f"Last journaled instant: {last['date']} ({last['verdict']}; trade history {last.get('history', 'n/a')}).")
    elif now < first + 86_400:
        lines.append('No instant decided yet. The first one is processed by the run that follows the campaign run of the next day.')
    else:
        lines.append('No instant decided yet. Read the ATTENTION lines below or the logs.')
    for name, v in (run or {}).get('errors', {}).items():
        lines.append(f'ATTENTION: error in {name}: {v}')
    for name, v in (run or {}).get('stopped', {}).items():
        lines.append(f'ATTENTION: {name} stopped: {v}')
    if (run or {}).get('deferred'):
        lines.append(f"Deferred: {run['deferred']}.")
    for date, v in (run or {}).get('instants', {}).items():
        if v['verdict'] == 'deferred':
            lines.append(f"Deferred: {date}: {v['why']}.")
    for latch in campaign.latches():
        lines.append(f'ATTENTION: the campaign holds a {latch} refusal on record.')

    unavailable = [r['date'] for r in decided if r.get('rows') and r.get('history') != 'complete']
    if unavailable:
        lines.append(f'Instants decided without CT-D and CT-E: {", ".join(unavailable)}.')
    for study in STUDIES:
        for sample in ('full', 'matched'):
            lines += ['', f'## {study.title()} accounts, {sample} sample (USD 1,000 each, settled positions only in P&L)', '',
                      '| Model | Arm | Positions | Settled | Events | Net P&L | Per $ deployed | On capital | Expected per $ | Max drawdown | Capital use |',
                      '|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|']
            for model in ACCOUNTS[study]:
                for arm in ARMS:
                    a = accounts.account(positions[f'{study}|{model}|{arm}|{sample}'], proof, first, now)
                    lines.append(f"| {model} | {arm} | {a['positions']} | {a['settled']} | {a['events']} | {money(a['net_pnl_usd'])} | "
                                 f"{ratio(a['return_per_dollar'])} | {ratio(a['return_on_initial_capital'])} | "
                                 f"{ratio(a['expected_return_per_dollar'])} | {ratio(a['max_drawdown'])} | {ratio(a['capital_utilization'])} |")
        lines += ['', f'### {study.title()} stress: net P&L of the reference full-sample accounts, same acquisitions repriced', '',
                  '| Model | ' + ' | '.join(accounts.STRESS) + ' |', '|---|' + '---:|' * len(accounts.STRESS)]
        for model in ACCOUNTS[study]:
            a = accounts.account(positions[f'{study}|{model}|reference|full'], proof, first, now)
            lines.append(f"| {model} | " + ' | '.join(money(a['stress_net_usd'][k]) for k in accounts.STRESS) + ' |')

    funnel = funnels(records)
    if funnel:
        statuses = sorted({k for c in funnel.values() for k in c if k.startswith('status:')})
        lines += ['', '## Coverage and execution (all instants)', '',
                  '| Study and model | Scored | Predicted | Accepted | ' + ' | '.join(s[7:] for s in statuses) + ' |',
                  '|---|---:|---:|---:|' + '---:|' * len(statuses)]
        for key, c in funnel.items():
            lines.append(f"| {key} | {c['scored']} | {c['predicted']} | {c['accepted']} | " + ' | '.join(str(c[s]) for s in statuses) + ' |')
    got = inputs(records)
    if got:
        lines += ['', '## Inputs (book midpoint against last trade: the training mismatch)', '', '```', json.dumps(got, indent=1), '```']
    lines += ['', 'Predictive scores (log loss, Brier, calibration) are computed once, at the registered point: the same rows carry the',
              "campaign's one-time tests. A figure above is descriptive and supports no claim of profit.", '',
              'Market data: (c) Vike (vike.io).']
    if (REPORTS / 'final_evaluation.md').exists():
        lines.append('The registered evaluation has been written: reports/continuous_4/final_evaluation.md')
    return '\n'.join(lines) + '\n'


def write(campaign: Campaign, state: Path, now: float, run: dict) -> Path:
    state.mkdir(parents=True, exist_ok=True)
    path = state / 'status.md'
    path.write_text(build(campaign, state, now, run))
    return path
