"""Experiment 2 report, generated from result files only. Aggregates only: no per-market row is written to reports/."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.multi_strategy import expansion as X, runner   # noqa: E402

OUT = X.OUT


def j(name):
    p = OUT / name
    return json.loads(p.read_text()) if p.exists() else None


def money(x):
    return 'N/A' if x is None else f'{"-" if x < 0 else ""}${abs(x):,.2f}'


def pct(x, d=2):
    return 'N/A' if x is None else f'{x * 100:.{d}f}%'


def num(x, d=3):
    return 'N/A' if x is None else f'{x:.{d}f}'


def table(head, rows):
    align = ['---'] + ['---:'] * (len(head) - 1)
    return ['| ' + ' | '.join(head) + ' |', '|' + '|'.join(align) + '|'] + ['| ' + ' | '.join(str(c) for c in r) + ' |' for r in rows] + ['']


def portfolio_rows(comparison, arm, mode='first_row_in_window', ledgers=None):
    """One accounting basis per table: the frozen journal, or (when `ledgers` is given) the replay that reuses settled cash."""
    rows = []
    for sid in sorted(comparison):
        c = comparison[sid][mode].get(arm)
        s = c if ledgers is None else ledgers.get(sid, {}).get(arm)
        if s is None:
            continue
        net, gross = s['net_realized_pnl'], s['gross_pnl_before_fees']
        double = None if net is None or gross is None else 2 * net - gross          # fees = gross - net on settled positions
        rows.append([sid, s['acquisitions'], s['settled_positions'], s['pending_positions'], money(s.get('total_acquisition_cost') if s['acquisitions'] else None), money(net),
                     pct(s.get('return_on_deployed_capital_settled')), pct(s.get('win_rate'), 1), pct(s.get('breakeven_win_frequency'), 1), money(double),
                     money((s.get('profit_concentration') or {}).get('net_excluding_top5_clusters')), (s.get('profit_concentration') or {}).get('clusters_settled', 0),
                     c['screen'][0] if ledgers is None and mode == 'first_row_in_window' else ('sensitivity only' if mode != 'first_row_in_window' else s['economic_results'].split(':')[0])])
    return rows


HEAD = ['Strategy', 'Acquired', 'Settled', 'Pending', 'Cost', 'Net P&L (settled)', 'Net / deployed', 'Win rate', 'Break-even', 'Net at 2x fees', 'Net without top 5 clusters', 'Clusters', 'Screen']


CAMPAIGN_START = 1796519000     # first request of the recovery campaign (2026-12-06 01:03 UTC)


def resources() -> dict:
    entries = json.loads((ROOT / 'data/download_ledger.json').read_text())['entries']
    last = json.loads((ROOT / 'data/multi_strategy/quota_state.json').read_text())['last']
    use = {'campaign_bytes': sum(e['bytes'] for e in entries if e['unix'] >= CAMPAIGN_START), 'cumulative_bytes': sum(e['bytes'] for e in entries),
           'storage_bytes': sum(p.stat().st_size for p in (ROOT / 'data').rglob('*') if p.is_file()), 'vike_remaining': last['remaining'], 'vike_limit': last['limit'],
           'vike_reset': last['reset_raw'], 'expenditure_usd': 0}
    (OUT / 'resource_usage.json').write_text(json.dumps(use, indent=1, sort_keys=True) + '\n')
    return use


def build() -> str:
    doc = X.verify()
    am = X.amended()
    uni, settle, inv = j('universe_summary.json'), j('settlement_status.json'), j('inventory_summary.json')
    led, cmpn = j('portfolio_ledgers.json'), j('portfolio_comparison.json')
    funnel, stats = j('execution_funnel.json'), j('statistical_evaluation.json')
    meta = j('metadata_status.json')
    recs = X.records()
    refusal = json.loads((X.ARCHIVE / 'refusal.json').read_text())
    lines = ['# Experiment 2: expanded multi-strategy comparison', '',
             f"Registration `{doc['registration_hash']}`" + (f", amendment A1 `{am['amendment_hash']}`." if am else '.') +
             ' Retrospective recorded top-of-book paper simulation: no order, wallet, key or spend. Data © Vike (vike.io). A negative answer is a valid result.', '',
             '## What data it uses', '',
             f"The first registered request, a {refusal['date']} file, was refused (HTTP 403) and no file dated that day or later was requested again. Amendment A1, written before any new quote "
             'was received, moved the acquisition to categories of 16 November that the provider serves to this key and that had never been downloaded.', '']
    lines += table(['Category', 'Day', 'Bytes'], [[r['category'], r['date'], f"{r['file_bytes']:,}"] for r in recs])
    lines += [f"Total acquired: {sum(r['file_bytes'] for r in recs):,} bytes. **This is still one UTC day**: more categories and conditions, not more days.", '',
              '## Universe (built without reading any outcome)', '',
              f"Conditions in the files: {uni['conditions_in_partitions']:,}. Admitted: {uni['conditions_admitted']:,} in {uni['slug_families']:,} slug families. "
              f"Decision instants inside the day: {uni['decision_instants_inside_recorded_days']:,}; usable at decision time: **{uni['decision_instants_usable']:,}** "
              '(experiment 1 had 3).', '']
    lines += table(['Exclusion', 'Conditions'], [[k.replace('_', ' '), f'{v:,}'] for k, v in uni['exclusions'].items()])
    lines += table(['Horizon', 'Usable decisions'], [[k, f'{v:,}'] for k, v in uni['usable_by_horizon'].items()])
    lines += table(['Category', 'Usable decisions'], [[k, f'{v:,}'] for k, v in uni['usable_by_category'].items()])
    lines += table(['Settlement structure', 'Conditions'], [[k, f'{v:,}'] for k, v in uni['admitted_by_structure'].items()])
    if meta:
        lines += [f"Metadata: {meta['with_metadata']:,} of {meta['conditions_in_partitions']:,} conditions obtained before the request reserve was reached; completed list queries: "
                  f"{', '.join(meta['list_queries_completed'])}. The sample over-represents markets whose title names these dates. It is an inclusion rule, not a random sample.", '']
    lines += ['## Settlement', '',
              f"Needed: {settle['needed']:,} conditions ({settle['conditions_with_positions']:,} holding a position in a frozen journal, {settle['other_accepted_signals_only']:,} only needed "
              f"by the accounting replay, a tier added after the first results that changes no decision). Verified on chain: {settle['verified']:,}. Not yet looked up: "
              f"{settle['not_yet_looked_up']:,} ({settle['held_not_yet_looked_up']:,} holding a frozen-journal position). Bulk provider pages: {settle['bulk_pages']}. "
              f"Stopped early: {settle['stopped'] or 'no'}.", '']
    if settle['pending_reasons']:
        lines += table(['Reason pending', 'Conditions'], [[k, v] for k, v in sorted(settle['pending_reasons'].items(), key=lambda kv: -kv[1])])
    e = settle['end_date_stability']
    if e.get('n'):
        lines += [f"End-date check on {e['n']:,} verified conditions: resolution came {num(e['median_hours_after_end'], 1)} h after the scheduled end at the median "
                  f"(range {num(e['min_hours'], 1)} to {num(e['max_hours'], 1)} h); {e['resolved_before_scheduled_end']:,} resolved before it. Where the end is not the moment the "
                  'event happens (many sports markets), a horizon label such as 7d does not mean seven days before the event.', '']
    comp = cmpn['portfolio_comparison']
    for arm, title in ((runner.REFERENCE_ARM, 'Registered reference portfolios ($1,000 each, first recorded row after 600 s)'), (runner.TARGET_ARM, 'TARGET50 portfolios ($1,000 each)')):
        lines += [f'## {title}', '', '### A. Frozen journal (registered basis: no payout is reused)', '']
        lines += table(HEAD, portfolio_rows(comp, arm))
        lines += ['### B. Accounting replay (settled cash reused from its historical availability time)', '',
                  'Same frozen decisions; reused cash can fund more of them. Pending positions are not counted as zero.', '']
        lines += table(HEAD[:-1] + ['Status'], portfolio_rows(comp, arm, ledgers=led['portfolios']))
    lines += ['## Why accepted signals did or did not become positions (reference arm)', '']
    rows = []
    for sid, d in sorted(funnel['strategy_execution_comparison'].items()):
        f = d['first_row_in_window'][runner.REFERENCE_ARM]
        why = ', '.join(f'{k} {v}' for k, v in sorted(f['execution_reasons'].items(), key=lambda kv: -kv[1]))
        rows.append([sid, f['valid_rule_invocations'], f['eligible_signals'], f['simulated_acquisitions'], why or 'none'])
    lines += table(['Strategy', 'Model invocations', 'Accepted signals', 'Acquisitions', 'Execution outcomes'], rows)
    lines += ['## Portfolio groups (sums across independent accounts, never one account)', '']
    lines += table(['Group', 'Accepted signals', 'Acquisitions', 'Distinct markets', 'Settled', 'Pending', 'Realized P&L summed over accounts'],
                   [[k, v['accepted_signals'], v['acquisitions'], v['distinct_conditions'], v['settled'], v['pending'], money(v['realized_pnl_sum_over_portfolios'])] for k, v in inv['totals'].items()])
    lines += ['## State-in-force sensitivity (exploratory, S1-P0-T600)', '',
              'The quote in force at decision plus latency is assumed still available. In a change-only archive that assumption cannot be checked, so these results are reported apart and never merged.', '']
    lines += table(HEAD, portfolio_rows(comp, runner.REFERENCE_ARM, 'state_in_force'))
    s = stats['statistical_evaluation']
    p = s['primary_H_EM1_NET']
    w = p['event_weighted_slug_family'] or {}
    lines += ['## Registered tests', '', f"Primary (EM1 {p['arm']}, frozen basis, net per dollar deployed on settled positions): **{pct(p['estimate'])}**. Weighted by slug family: "
              f"{pct(w.get('estimate'))}, 95% cluster-bootstrap interval {pct((w.get('ci95') or [None, None])[0])} to {pct((w.get('ci95') or [None, None])[1])}, {w.get('clusters')} families. "
              f"Status: {p['status']}. The registration claims no significance for a single day.", '']
    adj = s['holm_adjusted_p_secondary_family']
    lines += table(['Calibration replication', 'Decisions', 'Clusters', 'Mean price', 'Win frequency', 'Gap', '95% interval', 'Holm p', 'Status'],
                   [[k, r.get('n', 0), r.get('clusters', 0), num(r.get('mean_price')), num(r.get('frequency')), num(r.get('gap')),
                     'N/A' if not r.get('ci95') else f"{r['ci95'][0]:.3f} to {r['ci95'][1]:.3f}", num(adj.get(f'REP-{k}')), r['status']] for k, r in s['replication'].items()])
    lines += table(['C5 model against the market price', 'Decisions', 'Clusters', 'Brier model', 'Brier market', 'Difference (negative favours model)', '95% interval', 'Holm p', 'Status'],
                   [[k, r.get('n', 0), r.get('clusters', 0), num(r.get('brier_model'), 5), num(r.get('brier_market_B0'), 5), num(r.get('difference_model_minus_market'), 5),
                     'N/A' if not r.get('ci95') else f"{r['ci95'][0]:.5f} to {r['ci95'][1]:.5f}", num(adj.get(f'REP-{k}')), r['status']] for k, r in s['c5_predictive'].items()])
    use = resources()
    lines += ['## Resources used', '']
    lines += table(['Measure', 'Value'], [['Downloaded in this campaign', f"{use['campaign_bytes'] / 1e9:.2f} GB (session cap 2 GB)"],
                                          ['Downloaded cumulatively', f"{use['cumulative_bytes'] / 1e9:.2f} GB of 50 GB"],
                                          ['Local data directory', f"{use['storage_bytes'] / 1e9:.2f} GB of 10 GB"],
                                          ['Provider requests left at last observation', f"{use['vike_remaining']} of {use['vike_limit']} (reset header {use['vike_reset']})"],
                                          ['Money spent', '$0']])
    lines += ['## Limits', '',
              '* One UTC day. No weekly, monthly or annual statement is possible.',
              '* Top of book only; depth beyond the best level is never assumed. Fees are an assumed schedule.',
              '* Slug families are a proxy for events; markets of one game or one city can be strongly dependent across families.',
              '* End dates were retrieved after the event.',
              '* Most categories here (sports, crypto, weather, pop-culture) were rare or absent in the experiment 1 pilot; the models were frozen before and not refitted.',
              '* A strategy that passes the screen is only a candidate for a fresh evaluation on new data. Nothing here is confirmation.', '']
    return '\n'.join(lines)


if __name__ == '__main__':
    (OUT / 'report.md').write_text(build())
    print(OUT / 'report.md')
