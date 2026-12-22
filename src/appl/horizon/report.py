"""The CONTINUOUS-3 documents, generated from the result files. Aggregates only: no market, event or identifier."""
from __future__ import annotations

import json
from datetime import datetime, timezone

from ..config import Config
from . import OUT, STATE
from . import data as H
from . import model as M
from .walkforward import VARIANTS

CANDS = M.CANDIDATES
ALL = CANDS + ('S0', 'CT-E')
day = lambda ts: datetime.fromtimestamp(ts, timezone.utc).date().isoformat()
pct = lambda x, d=1: f'{100 * x:.{d}f}%'
sd = lambda x: f'{x:+.5f}'


def load(name: str) -> dict:
    return json.loads((OUT / f'{name}.json').read_text())


def table(head: list, rows: list) -> list:
    return ['| ' + ' | '.join(head) + ' |', '|' + '---|' * len(head)] + ['| ' + ' | '.join(str(c) for c in r) + ' |' for r in rows]


def write(name: str, lines: list) -> None:
    (OUT / f'{name}.md').write_text('\n'.join(lines) + '\n')


def diff(r: dict, unit: str = 'event') -> str:
    ll = r['log_loss']
    return f"{sd(ll['difference'])} [{sd(ll[unit]['lo'])}, {sd(ll[unit]['hi'])}]"


def feasibility(f: dict) -> None:
    c, s, q = f['coverage'], f['schedule'], f['quotes']
    cats = sorted(c['by_category_and_bin'])
    lag = s['closed_minus_scheduled_end_days']
    lines = ['# Dataset feasibility', '', 'Generated from `dataset_feasibility.json`. No outcome was read for this audit.', '',
             '## Answer', '',
             '**Predictive research from 1 hour to about 10 days is feasible on trade-price history. Beyond 10 days it is thin, and no '
             'economic claim is verifiable at any horizon, because no historical quote exists.**', '',
             '## Size', '',
             f"* {f['markets']:,} non-sport markets, {f['events']:,} events, {f['families']:,} event families (recurring series).",
             f"* {f['live_market_hours_between_1h_and_30d']:,.0f} live market-hours between 1 hour and 30 days before the scheduled end; "
             f"{f['drawn_observations']:,} decision instants drawn from them.", '',
             '## Events per category and horizon', '']
    lines += table(['Category'] + list(H.BINS), [[k] + [c['by_category_and_bin'][k][b]['events'] for b in H.BINS] for k in cats])
    unsupported = [f'{k} {b}' for k in cats for b in H.BINS if b not in c['supported_cells'][k]]
    lines += ['', f"Cells under {f['support_min_events']} events get no model: {', '.join(unsupported)}.", '',
              '## Events per price band and horizon', '']
    lines += table(['Price of first outcome'] + list(H.BINS) + ['observations'],
                   [[band] + [row[b] for b in H.BINS] + [f"{row['all']['observations']:,}"] for band, row in c['by_price_band'].items()])
    five = [v for k, v in f['timestamps'].items() if 'five' in k]
    lines += ['', '## Timestamps and availability', '',
              f"* Grid stamps are regular: {min(v['share_within_60s_of_grid'] for v in f['timestamps'].values()):.1%} within 60 s of the "
              f"grid, no duplicate, gaps over 1.5 steps {min(v['share_of_gaps_over_1.5_steps'] for v in five):.2%} to "
              f"{max(v['share_of_gaps_over_1.5_steps'] for v in five):.2%} on the five-minute grid.",
              f"* Age of the value used: median {f['age_of_grid_value_s']['p50']:.0f} s, p90 {f['age_of_grid_value_s']['p90']:.0f} s. "
              'The grid is filled even without trades, so this is not the age of the last trade.',
              f"* Hours since the price last moved 2 points (capped at {f['hours_since_change_cap']}): median "
              f"{f['hours_since_price_last_changed']['p50']:.0f}, p75 {f['hours_since_price_last_changed']['p75']:.0f}.",
              '* **Genuine timestamped:** the price grid stamps and the close time. **Reconstructed after the fact:** the scheduled end, '
              'category, title, neg-risk flag and market list, all read after the markets closed. Whether a grid value was published at '
              'its stamp cannot be checked.',
              f"* Scheduled end is not resolution time: close minus scheduled end is {lag['p10']:.1f} days at p10, {lag['p50']:.2f} at "
              f"the median, {lag['p90']:.1f} at p90. {s['share_closed_more_than_1d_early']:.0%} closed more than a day early, "
              f"{s['share_closed_more_than_2d_late']:.0%} more than two days late.",
              f"* Verified resolution times: {f['verified_resolution_times']['verified']} of "
              f"{f['verified_resolution_times']['checked']} probed. Training therefore uses close time plus two days.", '',
              '## Fees and execution data', '',
              f"* {f['fees']['share']:.0%} of these markets had fees enabled; the amount actually charged is not recorded.",
              f"* **No historical bid, ask or depth.** The trade tape's `pre_bid` and `pre_ask` columns are equal on "
              f"{q['share_where_bid_equals_ask']:.0%} of {q['dataset_b_rows_with_pre_bid_and_ask']:,} rows: they are the previous trade "
              'price.', '',
              '## Dependence', '']
    d = f['dependence']
    lines += [f"* Markets per event: median {d['markets_per_event']['p50']:.0f}, cap {d['markets_per_event']['p99']:.0f} (sampling).",
              f"* Instants per event: median {d['observations_per_event']['p50']:.0f}. Weighted so each event counts once per bin.",
              f"* {d['share_of_events_in_families_of_10_or_more']:.0%} of events belong to a family of 10 or more; the largest has "
              f"{d['largest_family_events']}. Events are not independent draws.",
              f"* {d['share_of_markets_in_neg_risk_events']:.0%} of markets sit in mutually exclusive groups.", '',
              '## Selection and survivorship', '',
              '* Sampled by listing tag and end day, first events by creation order; never by volume, price or outcome.',
              '* Only **closed** events were listed: whatever never resolved is missing.',
              f"* {d['share_of_markets_in_partially_sampled_events']:.0%} of markets come from events cut to 12 markets; only 4 per event "
              'have the fine price history used here.',
              '* A market that closed before an instant, or was less than a day old, has no observation there. Long horizons therefore '
              'keep only long-lived markets.']
    write('dataset_feasibility', lines)


def validation(p: dict) -> None:
    lines = ['# Chronological validation audit', '', 'Generated from the walk-forward logs.', '']
    rows = []
    for name, v in VARIANTS.items():
        info = json.loads((STATE / f'walkforward_{name}.json').read_text())
        b = info['blocks']
        rows.append([name, len(b), info['skipped_too_little_history'], f"{b[0]['train_events']} to {b[-1]['train_events']}",
                     'yes' if all(x['latest_training_close_plus_embargo'] < x['start'] for x in b) else '**NO**',
                     sum(x['events_shared_with_training'] for x in b), v['embargo_days'],
                     'yes' if v['family_excluded'] else 'no', v['lag']])
    lines += table(['Run', 'blocks', 'skipped (under 200 events)', 'training events', 'all training outcomes before block',
                    'events shared with a block', 'embargo days', 'families removed', 'price lag steps'], rows)
    lines += ['', f"Instants scored: {day(p['first_instant'])} to {day(p['last_instant'])}, {p['rows']:,} instants, "
              f"{p['markets']:,} markets, {p['events']:,} events, {p['families']:,} families.", '',
              '* Scalers and penalties are fitted on training rows only.',
              '* A test flips the outcomes of the last block and checks that its predictions do not move.',
              '* The older-price run lags the price and the features together. A first run lagged only the price; it was stopped '
              'before any score was computed, and fixed.',
              '* Not protected against: metadata edited after the fact (scheduled end, category), and design choices informed by earlier '
              'studies of the same data.']
    write('validation_audit', lines)


def predictive(p: dict) -> None:
    prim = p['primary']
    lines = ['# Predictive results', '', '**Developmental. No independent test data exists.** Difference = model minus market; '
             'negative is better. Intervals are 95%.', '', '## Primary comparisons (drawn instants)', '']
    lines += table(['Model', 'log loss difference, by event', 'by end week', 'by family', 'Holm p', 'Brier difference'],
                   [[m, diff(prim[m]), diff(prim[m], 'end_week'), diff(prim[m], 'family'),
                     f"{p['holm'][m]:.2f}" if m in p['holm'] else 'not tested', sd(prim[m]['brier']['difference'])] for m in ALL])
    lines += ['', f"Market log loss: {prim['CT-A']['log_loss']['base']:.4f}.", '', '## Gates', '']
    lines += table(['Model', 'G1 better, Holm', 'G2 all periods', 'G3 week and family', 'G4 monotone', 'G5 sensitivities', 'all'],
                   [[m] + ['pass' if p['gates'][m][g] else 'fail' for g in ('G1', 'G2', 'G3', 'G4', 'G5', 'passes_predictive_gates')]
                    for m in CANDS])
    lines += ['', '## Calibration (intercept 0 and slope 1 are perfect)', '']
    lines += table(['Model', 'intercept', 'slope'], [['market' if m == 'B0' else m, f"{v['intercept']:.3f} (se {v['intercept_se']:.3f})",
                                                      f"{v['slope']:.3f} (se {v['slope_se']:.3f})"] for m, v in p['calibration'].items()])
    lines += ['', 'The market is slightly under-confident (slope above 1). The models correct the slope; this does not lower the loss.',
              '', '## Against simple horizon-specific calibration (S0)', '']
    lines += table(['Model', 'difference against S0, by event'], [[m, diff(r)] for m, r in p['against_S0'].items()])
    lines += ['', '## By period and horizon (log loss difference against the market)', '']
    lines += table(['Slice'] + list(ALL), [[k] + [sd(v[m]['log_loss']['difference']) for m in ALL]
                                           for k, v in list(p['by_period'].items()) + list(p['by_bin'].items())])
    lines += ['', '## By category', '']
    lines += table(['Category', 'events'] + list(ALL), [[c, v['CT-A']['n_events']] + [sd(v[m]['log_loss']['difference']) for m in ALL]
                                                        for c, v in p['by_category'].items()])
    smallest = min(p['by_category_bh'].values())
    lines += ['', f"Smallest Benjamini-Hochberg q across categories and candidates: {smallest:.2f}. No category stands out. "
              'Geopolitics has no supported cell, so every model returns the market there.', '', '## Restrictions', '']
    lines += table(['Restriction'] + list(ALL), [[k] + [sd(v[m]['log_loss']['difference']) for m in ALL]
                                                 for k, v in p['restrictions'].items()])
    ex = p['exact_horizons']
    am = ex['against_market']
    lines += ['', '## Comparison with the existing models (the seven exact horizons)', '',
              f"{ex['rows']:,} rows, {ex['events']:,} events. Each line is paired on the rows that model covers.", '']
    lines += table(['Model', 'rows', 'log loss difference against market', 'note'],
                   [[m, f"{r['n_rows']:,}", diff(r), 'LEAKY: trained on later outcomes' if m in ex['leaky_reference'] else '']
                    for m, r in am.items() if r['n_rows']])
    lines += ['', 'Candidates against walk-forward refits of the existing models, on common rows:', '']
    lines += table(['Comparison', 'rows', 'difference, by event'],
                   [[k, f"{r['n_rows']:,}", diff(r)] for k, r in ex['paired'].items() if r['n_rows'] and not k.startswith('S0')])
    ph = p['post_hoc']
    fb = ph['first_block']
    lines += ['', '## After-the-fact diagnostic (changes no verdict)', '',
              f"The sensitivity runs came out slightly better than the market while the main run came out slightly worse. They skip the "
              f"first weeks. The first block ({day(fb['start'])}, {fb['rows']} instants, little history) scored "
              f"{sd(fb['CT-A']['log_loss']['difference'])} for CT-A.", '']
    lines += table(['Model', 'without the first block, by event'],
                   [[m, diff(r)] for m, r in ph['without_first_block'].items()])
    lines += ['', 'Even so, every interval includes zero.', '']
    lines += table(['Variant', 'Model', 'main run on the same blocks', 'variant'],
                   [[v, m, sd(x['main_run']), sd(x['variant'])] for v, r in ph['variants_on_their_own_blocks'].items()
                    for m, x in r.items()])
    se = prim['CT-C']['log_loss']['event']['se']
    mde = 2.8 * se
    lines += ['', '## What this study could have seen', '',
              f"With this many events, a real improvement of about {mde:.4f} in log loss ({mde / prim['CT-C']['log_loss']['base']:.1%} of "
              f"the market's) had an 80% chance of being detected. Smaller effects cannot be ruled out. Detecting 0.0010 would need "
              f"about {p['events'] * (mde / 0.001) ** 2:,.0f} events."]
    write('predictive_results', lines)


def acct(a: dict) -> str:
    if not a['positions']:
        return 'no position'
    lo, hi = a['net_per_dollar_interval']
    if lo is None or hi is None:              # a single event has no interval
        return f"{pct(a['net_per_dollar_deployed'])} [no interval]"
    return f"{pct(a['net_per_dollar_deployed'])} [{pct(lo)}, {pct(hi)}]"


def economics(e: dict) -> None:
    lines = ['# Economic sensitivity: HYPOTHETICAL, not verified fills', '',
             'Trade-derived prices plus an assumed half-spread. No quote or depth existed. One position per market, the registered '
             'conservative acquisition rule, unchanged. Nothing here is a return anybody obtained.',
             f"Decisions run from mid-2025 to September 2026. Account figures cover that whole span and are not annualised.", '']
    for key, title in (('continuous_instants', 'Drawn instants (any time from 1 h to 30 d)'), ('exact_horizons', 'Exact horizons')):
        r = e[key]
        lines += [f'## {title}: base scenario, per share (the registered measure)', '']
        lines += table(['Model', 'positions', 'events', 'win rate', 'break-even', 'net per dollar', 'event-weighted, 95%', 'G6'],
                       [[m, b['acquisitions'], b['independent_events'], pct(b['win_rate']), pct(b['breakeven_win_rate']),
                         pct(b['net_per_dollar']),
                         f"{pct(b['net_per_dollar_event_weighted']['estimate'])} [{pct(b['net_per_dollar_event_weighted']['lo'])}, "
                         f"{pct(b['net_per_dollar_event_weighted']['hi'])}]", 'pass' if e['G6'][key][m] else 'fail']
                        for m, b in ((m, v['base']['per_share']) for m, v in r.items())])
        for arm in ('reference', 'TARGET50'):
            lines += ['', f'### USD 1,000 account, {arm}, base scenario', '']
            lines += table(['Model', 'positions', 'deployed USD', 'net USD', 'per dollar deployed, 95%', 'on initial capital',
                            'max drawdown', 'capital used', 'median days held', 'largest event / category share', 'net without top 1 / 5 events'],
                           [[m, a['positions'], f"{a['deployed']:,.0f}", f"{a['net_pnl']:+,.0f}", acct(a),
                             pct(a['return_on_initial_capital']), pct(a['max_drawdown']), pct(a['capital_utilization']),
                             f"{a['holding_days_median']:.1f}",
                             f"{pct(a['largest_event_share_of_cost'])} / {pct(a['largest_category_share_of_cost'])}",
                             f"{a['without_top1_events']['net_pnl']:+,.0f} / {a['without_top5_events']['net_pnl']:+,.0f}"]
                            for m, a in ((m, v['base'][arm]) for m, v in r.items())])
        lines += ['', '### Reference account, net per dollar deployed by scenario', '']
        lines += table(['Scenario'] + list(r), [[s] + [f"{acct(r[m][s]['reference'])} ({r[m][s]['reference']['positions']})" for m in r]
                                                for s in e['scenarios']])
        lines += ['']
    lines += ['## How to read this', '',
              '* The result depends on the assumed spread. Under 1 or 2 cents some accounts show a positive figure whose interval '
              'excludes zero; with the spreads measured earlier by price band they turn negative; at the 10-cent median seen in the '
              'small Vike pilot there is almost nothing to buy.',
              '* The account intervals weight each dollar; the registered measure weights each event per share. They disagree, and only '
              'the registered one decides.',
              '* Dozens of account lines were computed and none is corrected for multiple testing.',
              '* CT-D shows the largest figures without predicting better than the market. A likely explanation, not tested: its trend '
              'features trade on trade-price noise that no real quote would offer.',
              '* TARGET50 results swing widely with the order of a few large positions.',
              '* The liquidity limit (100 shares, or 20) is an assumption.']
    write('economic_sensitivity', lines)


def applicability(a: dict) -> None:
    new = a['continuous']
    prov = a['with_provider_quotes']
    live = sum(new['supported_share_by_bin'].values())
    tradeable = sum(v * a['share_of_drawn_instants_with_price_0.02_to_0.98'][b] for b, v in new['supported_share_by_bin'].items())
    lines = ['# Horizon and category applicability', '',
             f"Same markets and denominator as CONTINUOUS-2: live time of {a['markets_all_non_sport']:,} non-sport development markets "
             '(modelled categories).', '']
    lines += table(['Measure', 'share of live market time'],
                   [['Frozen models (windows at seven instants)', pct(a['frozen_models_share'])],
                    ['Any time 1 h to 30 d', pct(new['share_1h_to_30d'])],
                    ['Continuous candidates, supported cells only', pct(live)],
                    ['... and price between 0.02 and 0.98 (estimated from the drawn instants)', pct(tradeable)],
                    ['Frozen, times fresh-quote share of the Vike pilot (assumed independent)', pct(prov['before'])],
                    ['Continuous, same assumption', pct(prov['after'])]])
    lines += ['', '## Category by horizon (share of that category\'s live time covered)', '',
              'The six horizon columns add up to the total.', '']
    lines += table(['Category', 'markets', 'total'] + [b for b in H.BINS],
                   [[c, f"{v['markets']:,}", pct(v['share_supported'])] + [pct(v['supported_share_by_bin'][b]) for b in H.BINS]
                    for c, v in a['by_category'].items()])
    lines += ['', '## What each candidate needs', '']
    lines += table(['Candidate', 'inputs'], [[k, v] for k, v in a['candidates'].items()])
    lines += ['', f"A seven-day price feature could be computed for only {pct(a['share_of_drawn_instants_with_seven_day_history'])} of "
              'the drawn instants, largely because fine history was collected for the last 14 days before each end. CT-D still runs '
              'without it (missing features count as zero), so its test understates what a complete history might add, or not.', '',
              'Most of the new coverage is between 3 and 30 days before the end. Coverage is not accuracy.', '',
              '## Throughput on this Mac (synthetic observations)', '']
    bench = a['benchmark']
    lines += table(['Candidate', 'terms', 'rows per second in batches', 'one prediction, ms', 'same input gives same bytes'],
                   [[m, bench[m]['terms'], f"{bench[m]['batch_rows_per_second']:,.0f}", f"{bench[m]['single_prediction_ms']:.2f}",
                     'yes' if bench[m]['deterministic'] else 'NO'] for m in CANDS])
    lines += ['', f"Peak memory of the run: {bench['peak_memory_mb']:,.0f} MB. Times exclude computing CT-D's features from price history."]
    write('applicability', lines)


def readme(f: dict, p: dict, e: dict, a: dict) -> None:
    passed = [m for m in CANDS if p['gates'][m]['passes_predictive_gates']]
    econ = [f'{m} ({k})' for k, v in e['G6'].items() for m, ok in v.items() if ok and m in CANDS]
    diffs = [p['primary'][m]['log_loss']['difference'] for m in CANDS]
    tests = json.loads((OUT / 'test_results.json').read_text()) if (OUT / 'test_results.json').exists() else None
    verdict = 'NO GO' if not passed else 'CANDIDATES FOR PROSPECTIVE TEST: ' + ', '.join(passed)
    lines = ['# CONTINUOUS-3: horizon-aware models, results for owner review', '',
             'Offline research on datasets already used by earlier studies. No request, no purchase, no order. The scanner stays disabled.',
             '', f'## Verdict: **{verdict}**', '',
             'No continuous model predicts better than the market price on the registered test. Coverage rose a great deal; nothing '
             'else did.' if not passed else 'See the gate table; nothing here is confirmatory.', '',
             '## Four separate questions', '']
    lines += table(['Question', 'Answer'], [
        ['1. More of each market\'s life can be evaluated?',
         f"**Yes**: {pct(a['frozen_models_share'])} to {pct(a['continuous']['share_supported'])} of live time"],
        ['2. Better predictions than the market?',
         f"**No**: log loss differences {sd(min(diffs))} to {sd(max(diffs))} (positive is worse), smallest Holm p "
         f"{min(p['holm'].values()):.2f}; {len(passed)} of {len(CANDS)} candidates pass"],
        ['3. Better economic performance?',
         f"**Not shown**: {len(econ)} candidate results pass the registered economic test; figures depend on the assumed spread"],
        ['4. A genuine, transferable market advantage?', '**No evidence**, and this data could not establish one']])
    ex = p['exact_horizons']
    pairs = [r for k, r in ex['paired'].items() if r['n_rows'] and k.startswith('CT-') and not k.startswith('CT-E')]
    clear = [(k, r['log_loss']['event']) for k, r in ex['paired'].items()
             if r['n_rows'] and k.startswith('CT-') and not k.startswith('CT-E')
             and (r['log_loss']['event']['hi'] < 0 or r['log_loss']['event']['lo'] > 0)]
    listed = '; '.join(f"{k} is {sd(v['est'])} (p {v['p']:.2f})" for k, v in clear)
    beats = [m for m, r in ex['against_market'].items()
             if r['n_rows'] and m not in ex['leaky_reference'] and r['log_loss']['event']['hi'] < 0]
    lines += ['', '## Against the existing models', '',
              f"At the seven original instants, {len(pairs)} comparisons were made between a continuous candidate and a walk-forward "
              f"refit of EM1, EM2 or C1. Intervals excluding zero: {len(clear)}" + (f" ({listed}; negative means the candidate is "
              f"better; not corrected for {len(pairs)} comparisons)" if clear else '') + f". Models (old or new, leaky ones aside) that beat the "
              f"market clearly there: {', '.join(beats) if beats else 'none'}.",
              '', '## What matters', '',
              '* The models did learn something: they pull the calibration slope to about 1. It does not reduce the loss measurably.',
              f"* Simple calibration by horizon (S0) did as well as any of them ({sd(p['primary']['S0']['log_loss']['difference'])}).",
              '* The first weeks of the test, with little history, hurt. Without them the candidates are slightly better than the market, '
              'but every interval still includes zero. This was noticed after the results.',
              '* There is **no historical quote at all** in the development data. Every profit figure is a spread assumption.',
              '* Some hypothetical accounts are positive at a 1 to 2 cent spread and negative at measured spreads. Do not read them as '
              'returns.', '',
              '## Scanner', '', 'Not integrated: no candidate met the requirements. See [scanner_integration.md](scanner_integration.md).', '',
              '## Documents', '',
              '* [Dataset feasibility](dataset_feasibility.md)', '* [Formulas and assumptions](candidates.md)',
              '* Registration: `config/preregistration_continuous_3.yaml`', '* [Validation audit](validation_audit.md)',
              '* [Predictive results and comparison with existing models](predictive_results.md)',
              '* [Economic sensitivity](economic_sensitivity.md)', '* [Applicability and throughput](applicability.md)',
              '* [Daily campaign check](campaign_check.md)', '',
              '## Limitations', '',
              '* No independent test data: A and A2 were already used; the sealed period was not opened.',
              f"* {f['dependence']['share_of_events_in_families_of_10_or_more']:.0%} of events belong to large recurring families.",
              '* Scheduled end, category and market lists were read after the fact.',
              '* Trade prices for training, book midpoints in the scanner: an untested mismatch.',
              '* Outcome availability is assumed to be close time plus two days.', '',
              '## What would be needed to go further', '',
              '1. Recorded bid, ask and depth for non-sport markets, with receipt times (needs a permitted data source).',
              '2. A period observed after a model is frozen, registered before collection.',
              '3. Verified resolution times.',
              '4. Many more independent events, or a new source of information. More functional forms on the same price are unlikely '
              'to help.']
    if tests:
        lines += ['', '## Tests', '', f"Full suite: {tests['passed']} passed, {tests['failed']} failed, {tests['skipped']} skipped. "
                  f"{tests['how']}"]
    write('README', lines)


def scanner(p: dict, a: dict) -> None:
    passed = [m for m in CANDS if p['gates'][m]['passes_predictive_gates']]
    lines = ['# Scanner integration status', '',
             '**Not integrated.** ' + ('No candidate passes gates G1 to G5, and the registration allows integration only for those '
                                       'that do.' if not passed else 'Passing: ' + ', '.join(passed)),
             '', 'The scanner code, its configuration and its frozen model list are unchanged by CONTINUOUS-3. It remains disabled.', '',
             '## If a future model passes, what would change', '',
             '* A second kind of trigger: evaluate on each fresh book at any time from 1 h to 30 d, instead of only inside windows. The '
             'existing one-position-per-market rule already stops repeated signals.',
             '* A pinned model file with its hash, loaded like the frozen ones.',
             f"* Speed is not a constraint: about {a['benchmark']['CT-C']['single_prediction_ms']:.2f} ms per prediction for CT-C.",
             '* CT-D would also need seven days of price history, which the current provider feed does not supply.']
    write('scanner_integration', lines)


def run(cfg: Config) -> dict:
    f, p, e, a = (load(n) for n in ('dataset_feasibility', 'predictive_results', 'economic_results', 'applicability'))
    feasibility(f)
    validation(p)
    predictive(p)
    economics(e)
    applicability(a)
    scanner(p, a)
    readme(f, p, e, a)
    return {'written': sorted(x.name for x in OUT.glob('*.md'))}
