"""Audits of the first registered experiment, from files already on disk. No network request and no outcome selection.

Writes (aggregates only; per-condition tables stay under data/, which is never committed):
  reports/multi_strategy_economic/exclusion_audit.json   why 459 of 509 conditions were excluded
  reports/multi_strategy_economic/coverage_audit.json    why only 3 of 350 decisions lay inside the recorded data
  reports/multi_strategy_economic/position_inventory.json  every simulated position of every variant
  reports/multi_strategy_economic/recovery_report.md     the three above, in words, with numbers read from them
"""
from __future__ import annotations

import collections
import json
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

import polars as pl                                                   # noqa: E402

from appl.em1_paper.engine import HORIZONS                            # noqa: E402
from appl.multi_strategy import dashboard_data, negrisk               # noqa: E402
from appl.multi_strategy import pipeline as P                         # noqa: E402

OUT = P.OUT
DAY_START = datetime(2026, 11, 16, tzinfo=timezone.utc).timestamp()
DAY_END = DAY_START + 86400


def utc(t):
    return None if t is None else datetime.fromtimestamp(t, timezone.utc).strftime('%Y-%m-%d %H:%M:%S')


def load():
    data, _ = P.archive_frame()
    look = {}
    for line in (P.ARCHIVE / '_market_lookup.jsonl').read_text().splitlines():
        row = json.loads(line)
        look[row['condition_id'].lower()] = row
    manifest = json.loads((OUT / 'candidate_manifest.json').read_text())
    return data, look, manifest


def neg_risk_class(row):
    if 'neg_risk' not in row:
        return 'missing field'
    v = row['neg_risk']
    if v is None:
        return 'null'
    if v is True or v == 1:
        return 'explicitly true or 1'
    if v is False or v == 0:
        return 'explicitly false or 0'
    return f'unexpected type {type(v).__name__}'


def exclusions(data, look, manifest):
    tokens = collections.defaultdict(set)
    for r in data.select('condition_id', 'token_id').unique().to_dicts():
        tokens[r['condition_id'].lower()].add(r['token_id'])
    flags = collections.Counter({k: 0 for k in ('explicitly true or 1', 'explicitly false or 0', 'null', 'missing field', 'unexpected type')})
    mapping = collections.Counter({k: 0 for k in ('ordinary USDC.e binary', 'alternative (wrapped) collateral', 'token identity mismatch', 'neither structure')})
    cross = collections.Counter()
    excluded = {c.lower() for ids in manifest['excluded_ids'].values() for c in ids}
    for cid in sorted(tokens):
        row = look[cid]
        flag = neg_risk_class(row)
        ids = [str(t) for t in row.get('token_ids') or []]
        if set(ids) != tokens[cid]:
            kind = 'token identity mismatch'
        else:
            kind = {negrisk.ORDINARY: 'ordinary USDC.e binary', negrisk.NEGRISK: 'alternative (wrapped) collateral', None: 'neither structure'}[negrisk.structure_of(cid, ids)]
        flags[flag] += 1
        mapping[kind] += 1
        cross[(flag, kind, 'excluded' if cid in excluded else 'admitted')] += 1
    vike2 = ROOT / 'data/archive/vike2'
    routing = json.loads((vike2 / 'routing_sample.json').read_text()) if (vike2 / 'routing_sample.json').exists() else None
    evidence = None
    if (vike2 / 'negrisk_collateral_evidence.json').exists():
        e = json.loads((vike2 / 'negrisk_collateral_evidence.json').read_text())
        evidence = negrisk.verify_collateral_evidence(e['redemption_log'], e['receipt'])
    count = lambda f, k: sum(n for (a, b, c), n in cross.items() if c == 'excluded' and a == f and b == k)
    return {'kind': 'exclusion_audit', 'source': 'data/archive/vike/_market_lookup.jsonl (already local; no new request)', 'conditions': len(tokens),
            'excluded_by_experiment_1': len(excluded), 'neg_risk_field': dict(flags), 'token_mapping': dict(mapping),
            'cross_tabulation': [{'neg_risk': a, 'mapping': b, 'experiment_1': c, 'conditions': n} for (a, b, c), n in sorted(cross.items())],
            'attribution': {'incomplete_metadata': sum(n for (a, b, c), n in cross.items() if c == 'excluded' and a in ('null', 'missing field')),
                            'different_settlement_structure_wrapped_collateral': count('explicitly true or 1', 'alternative (wrapped) collateral'),
                            'flagged_true_but_ordinary_token_structure': count('explicitly true or 1', 'ordinary USDC.e binary')},
            'on_chain_routing_sample': routing, 'neg_risk_collateral_evidence': evidence,
            'conclusion': ('Every exclusion carried an explicit neg_risk flag of 1; none was missing metadata. For the flagged conditions whose token ids are ordinary USDC.e '
                           'positions, the token id is a hash that includes the collateral, and the sampled fills went to the ordinary exchange: the flag does not describe their '
                           'settlement structure. Why the provider sets it is unknown. The original universe is unchanged; experiment 2 admits structures by token ids.')}


def coverage(data, look, manifest):
    frame = data.with_columns(pl.col('condition_id').str.to_lowercase())
    per_token = {}
    for (token,), g in frame.sort(['token_id', 'local_ts', 'ts']).group_by('token_id', maintain_order=True):
        per_token[token] = (g['condition_id'][0], g['local_ts'].to_numpy())
    by_condition = collections.defaultdict(list)
    for token, (cid, times) in per_token.items():
        by_condition[cid].append((token, times))
    admitted = {m['id'].lower() for m in manifest['markets']}
    table, tallies = [], {'admitted_50': collections.Counter(), 'all_509': collections.Counter()}
    for cid, pair in sorted(by_condition.items()):
        row = look[cid]
        end = row['end_date'] / 1000.
        first = max(t[0] for _, t in pair) / 1000.
        quote_last = [t[-1] / 1000. for _, t in pair]
        rec = {'condition_id': cid, 'admitted_by_experiment_1': cid in admitted, 'scheduled_end_utc': utc(end),
               'tokens': [{'token_id': k, 'first_quote_utc': utc(t[0] / 1000.), 'last_quote_utc': utc(t[-1] / 1000.), 'rows': len(t)} for k, t in pair], 'horizons': {}}
        for h, seconds in HORIZONS.items():
            due = end - seconds
            if due < DAY_START:
                why = 'decision before the recorded day'
            elif due >= DAY_END:
                why = 'decision after the recorded day'
            elif due < first:
                why = 'inside the day, before both tokens had a quote'
            elif due > min(quote_last):
                why = 'inside the day, after a token\'s last quote change (counted as uncovered by experiment 1)'
            else:
                why = 'covered'
            ages, nearest, execution = [], [], {}
            for _, t in pair:
                i = int((t <= due * 1000).sum()) - 1
                ages.append(None if i < 0 else due - t[i] / 1000.)
                k = int(abs(t - due * 1000).argmin())
                nearest.append(t[k] / 1000. - due)
            for lat in (300, 600):
                execution[str(lat)] = [bool(((t >= (due + lat) * 1000) & (t <= (due + lat + 60) * 1000)).any()) for _, t in pair]
            rec['horizons'][h] = {'decision_utc': utc(due), 'classification': why, 'quote_age_seconds_at_decision': ages,
                                  'nearest_quote_offset_seconds': nearest, 'row_in_execution_window_by_latency_and_token': execution}
            tallies['all_509'][why] += 1
            if cid in admitted:
                tallies['admitted_50'][why] += 1
        table.append(rec)
    P.jdump(P.STATE / 'coverage_per_condition.json', table)
    ends = collections.Counter(utc(look[c]['end_date'] / 1000.)[:7] for c in admitted)
    clock = collections.Counter(utc(look[c]['end_date'] / 1000.)[11:] for c in by_condition)
    dated = collections.Counter()
    for c in by_condition:
        for h, s in HORIZONS.items():
            if DAY_START <= look[c]['end_date'] / 1000. - s < DAY_END:
                dated[h] += 1
    rows = [t for r in table for t in r['tokens']]
    counts = sorted(t['rows'] for t in rows)
    last_hour = collections.Counter(t['last_quote_utc'][:10] for t in rows)
    inside = {k: sum(n for w, n in v.items() if w == 'covered' or w.startswith('inside')) for k, v in tallies.items()}
    return {'kind': 'coverage_audit', 'recorded_day_utc': '2026-11-16', 'archive_first_receipt_utc': utc(data['local_ts'].min() / 1000.),
            'archive_last_receipt_utc': utc(data['local_ts'].max() / 1000.), 'slots': {k: dict(v) | {'total': sum(v.values())} for k, v in tallies.items()},
            'decision_instants_inside_the_day': inside, 'decision_instants_inside_the_day_by_horizon_all_509': dict(dated),
            'admitted_end_months': dict(sorted(ends.items())), 'most_common_end_clock_times_utc': dict(clock.most_common(5)),
            'rows_per_token': {'median': counts[len(counts) // 2], 'p10': counts[len(counts) // 10], 'min': counts[0]},
            'tokens_by_day_of_last_quote': dict(last_hour),
            'causes': ['One UTC day of data: a condition has a decision at horizon h only if its scheduled end minus h falls on 16 November, and most politics and '
                       'technology conditions end months later.',
                       'Universe: 459 of 509 conditions had been removed by the neg_risk rule before coverage was counted.',
                       'The experiment 1 manifest also required the decision to precede each token\'s last quote change, although a change-only archive covers the whole day.',
                       'Not causes: end dates are in milliseconds and parsed as such; both tokens are present for every condition.'],
            'end_dates': 'retrieved after the event (limitation); the two settled conditions resolved after their scheduled end',
            'per_condition_table': 'data/multi_strategy/coverage_per_condition.json (local only)'}


def positions():
    exp = dashboard_data.experiments(ROOT, 'RECORDED')[0]['inventory']
    return {'kind': 'position_inventory', 'attribution': 'market names and quoted prices © Vike (vike.io)',
            'scheduled_decision_instants': exp['scheduled_decision_instants'], 'inside_recorded_data': exp['decision_instants_inside_recorded_days']
            if 'decision_instants_inside_recorded_days' in exp else exp['decision_instants_with_data'],
            'relying_on_data_past_its_end': exp['decision_instants_using_data_past_its_end'], 'totals': exp['totals'], 'positions': exp['positions'],
            'primary_comparison_has_none_because': ('the only accepted signals were EM1 14-day decisions at 2026-11-17 04:59 UTC, after the archive ends; under the registered '
                                                    'first-row-after-latency rule there is no row to fill (no_valid_post_latency_book); the state-in-force sensitivity carried the '
                                                    '16 November quote forward and filled'),
            'execution_rejections': {p['strategy'] + ' ' + p['arm']: p['reason'] for p in exp['portfolios'] if p['group'] in ('REFERENCE', 'TARGET50') and p['accepted_signals']}}


def money(x):
    return 'N/A' if x is None else f'{"-" if x < 0 else ""}${abs(x):,.4f}'


def report(ex, cov, pos, settle):
    lines = ['# Experiment 1: recovered results, exclusions and coverage', '',
             'Generated by `scripts/ms_recovery_audits.py` from result files. Paper simulation only; no order, wallet or key. © Vike (vike.io) for market names and prices.', '',
             '## Settlement', '',
             'The provider names the resolution block `resolved_block`; the parser looked for three other names, so both conditions were wrongly recorded as pending. '
             f"After the fix both were verified on Polygon (log, receipt, block time, payout, 128 confirmations): {settle.get('verified')} verified, {settle.get('applied')} positions settled, "
             f"{len(settle.get('pending') or {})} pending, {settle.get('vike_requests')} further provider requests.", '',
             '## Every simulated position, all variants', '',
             '| Strategy | Arm | Execution mode | Market | Side | Decision (UTC) | Price | Shares | Cost | Fees | Status | Payout | Net P&L | Data support |',
             '|---|---|---|---|---|---|---:|---:|---:|---:|---|---:|---:|---|']
    for p in pos['positions']:
        lines.append(f"| {p['strategy']} | {p['arm']} | {p['mode']} | {p['market']} | {p['side']} ({p['outcome']}) | {utc(p['decision_ts'])} | {p['acquisition_price']:.3f} | {p['shares']:.4f} | "
                     f"{money(p['cost'])} | {money(p['fees'])} | {p['settlement_status']} | {money(p['payout'])} | {money(p['net_pnl'])} | {p['data_support'].split(':')[0]} |")
    t = pos['totals']
    lines += ['', '| Portfolio group | Accepted signals | Acquisitions | Settled | Realized P&L summed over accounts | Unsupported by data |', '|---|---:|---:|---:|---:|---:|']
    for k, v in t.items():
        lines.append(f"| {k} | {v['accepted_signals']} | {v['acquisitions']} | {v['settled']} | {money(v['realized_pnl_sum_over_portfolios'])} | {v['positions_not_supported_by_data']} |")
    lines += ['', f"**Why the primary comparison shows no acquisition:** {pos['primary_comparison_has_none_because']}.", '',
              '**These positions are not evidence.** Both decisions and both fills are dated 17 November, but the archive holds only 16 November. '
              'The quotes used were 5 to 11 hours old at the decision and nothing at all is known about the book at the fill time. This broke the project rule that a fill never uses '
              'the last known book across missing data. The gain shown is arithmetic on an unsupported fill. The registered reference and TARGET50 portfolios hold their $1,000 in cash.', '',
              '## The 459 exclusions', '', '| neg_risk field | Conditions |', '|---|---:|']
    lines += [f'| {k} | {v} |' for k, v in ex['neg_risk_field'].items()]
    lines += ['', '| Token mapping | Conditions |', '|---|---:|'] + [f'| {k} | {v} |' for k, v in ex['token_mapping'].items()]
    lines += ['', '| neg_risk | Mapping | In experiment 1 | Conditions |', '|---|---|---|---:|']
    lines += [f"| {r['neg_risk']} | {r['mapping']} | {r['experiment_1']} | {r['conditions']} |" for r in ex['cross_tabulation']]
    a = ex['attribution']
    lines += ['', f"Excluded for incomplete metadata: {a['incomplete_metadata']}. Excluded with a genuinely different settlement structure (wrapped collateral): "
              f"{a['different_settlement_structure_wrapped_collateral']}. Excluded by the flag although the token ids are ordinary USDC.e positions: {a['flagged_true_but_ordinary_token_structure']}.", '']
    r = ex['on_chain_routing_sample']
    if r:
        lines += [f"On-chain routing sample ({r['windows']} windows of {r['blocks_per_window']} blocks on {r['day']}, {r['conditions_observed']} conditions seen):", '',
                  '| Provider neg_risk | Token collateral | Exchange that filled | Conditions |', '|---:|---|---|---:|']
        lines += [f"| {x['vike_neg_risk']} | {x['collateral_from_token_ids']} | {x['exchange']} | {x['conditions']} |" for x in r['table']]
    e = ex['neg_risk_collateral_evidence']
    if e:
        lines += ['', f"Wrapped collateral verified on chain in transaction `{e['transaction_hash']}`: adapter `{e['adapter']}` redeems against `{e['wrapped_collateral']}`, "
                  f"which burns it and releases the same amount of USDC.e. This supports the new adapter used by experiment 2 only. The original universe is unchanged.", '']
    lines += [ex['conclusion'], '', '## Why only 3 decisions were inside the data', '', f"Archive receipts run from {cov['archive_first_receipt_utc']} to {cov['archive_last_receipt_utc']} UTC.", '',
              '| Classification of a (condition, horizon) slot | 50 admitted | all 509 |', '|---|---:|---:|']
    keys = sorted((set(cov['slots']['admitted_50']) | set(cov['slots']['all_509'])) - {'total'}) + ['total']
    lines += [f"| {k} | {cov['slots']['admitted_50'].get(k, 0)} | {cov['slots']['all_509'].get(k, 0)} |" for k in keys]
    lines += [''] + [f'* {c}' for c in cov['causes']] + ['', f"End dates: {cov['end_dates']}.", '']
    return '\n'.join(lines)


def main():
    data, look, manifest = load()
    ex, cov, pos = exclusions(data, look, manifest), coverage(data, look, manifest), positions()
    settle = json.loads((OUT / 'settlement_status.json').read_text())
    P.jdump(OUT / 'exclusion_audit.json', ex)
    P.jdump(OUT / 'coverage_audit.json', cov)
    P.jdump(OUT / 'position_inventory.json', pos)
    (OUT / 'recovery_report.md').write_text(report(ex, cov, pos, settle))
    print(json.dumps({'exclusions': ex['attribution'], 'coverage_slots': cov['slots'], 'positions': len(pos['positions'])}, indent=1))


if __name__ == '__main__':
    main()
