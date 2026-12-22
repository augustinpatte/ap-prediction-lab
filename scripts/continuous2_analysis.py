"""CONTINUOUS-2, parts 3 and 5: what the frozen models can cover, and what that means for throughput and cost.

Offline, no request. Reads market dates and categories of the consumed development sets (never an outcome column), the pilot's
aggregate results, and signal COUNTS of the daily campaign's journals (no price, money or settlement). Writes JSON and the
generated reports in reports/continuous_2/.

    cd ../ap-prediction-lab && PYTHONPATH=../ap-prediction-lab-continuous/src .venv/bin/python \
        ../ap-prediction-lab-continuous/scripts/continuous2_analysis.py
"""
from __future__ import annotations

import json
import math
import sys
from datetime import datetime, timezone
from pathlib import Path

import polars as pl

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))

from appl.calibration.observations import HORIZONS  # noqa: E402
from appl.continuous import frozen, windows  # noqa: E402
from appl.em2 import data as D  # noqa: E402
from appl.em2.common import SPORTS  # noqa: E402

CAMPAIGN = ROOT.parent / 'ap-prediction-lab'
OUT = ROOT / 'reports/continuous_2'
DAY = 86_400
CATEGORIES = ('crypto', 'politics', 'weather', 'pop-culture', 'tech', 'finance', 'economy', 'geopolitics', 'other')


def markets() -> pl.DataFrame:
    parts = []
    for name in D.DATASETS:
        path = CAMPAIGN / 'data/processed' / name / 'markets.parquet'
        parts.append(pl.read_parquet(path, columns=['cid', 'category', 'start_ts', 'end_ts', 'closed_ts']))
    m = pl.concat(parts, how='vertical_relaxed').unique('cid', keep='first', maintain_order=True)
    return m.filter(~pl.col('category').is_in(list(SPORTS)) & pl.col('start_ts').is_not_null()
                    & (pl.col('end_ts') < D.HOLDOUT_FLOOR_TS))


def model_coverage(rows: list, model: str, horizons: tuple) -> dict:
    """Time shares inside the model's windows over the live, at-least-one-day-old time of each market."""
    alive = inside = continuous = 0.0
    opened, ever = 0, 0
    reach = dict.fromkeys(horizons, 0)
    for m in rows:
        start, end = m['start_ts'], m['end_ts']
        stop = end if m['closed_ts'] is None else min(end, m['closed_ts'])
        life = max(0, stop - start)
        first = start + windows.MIN_AGE_S
        alive += life
        got = 0
        for h in horizons:
            lo = end - HORIZONS[h]
            hi = lo + windows.width_s(model, h)
            a, b = max(lo, first), min(hi, stop)
            if b > a:
                inside += b - a
                reach[h] += 1
                got += 1
        opened += got
        ever += got > 0
        continuous += max(0, min(stop, end - HORIZONS['1h']) - max(first, end - HORIZONS['30d']))
    n = len(rows)
    return {'markets': n, 'share_ever_in_a_window': ever / n if n else None,
            'share_of_live_time_in_a_window': inside / alive if alive else None,
            'share_of_live_time_if_any_horizon_1h_to_30d': continuous / alive if alive else None,
            'windows_per_live_market_day': opened / (alive / DAY) if alive else None,
            'mean_live_days': alive / n / DAY if n else None,
            'share_of_markets_reaching_horizon': {h: reach[h] / n for h in horizons} if n else None}


def applicability(freshness: dict) -> dict:
    m = markets()
    by = {c: m.filter(pl.col('category') == c).to_dicts() for c in CATEGORIES}
    every = m.to_dicts()
    em1_cats = set(frozen.ModelSet().em1.models['24h'].cats) - set(SPORTS)
    horizons = tuple(HORIZONS)
    intervals = {model: {h: [round((HORIZONS[h] - windows.width_s(model, h)) / 3600, 4), round(HORIZONS[h] / 3600, 4)]
                         for h in (horizons if model != 'C1' else ('24h', '7d'))} for model in frozen.MODELS}
    matrix = {}
    for c in CATEGORIES:
        matrix[c] = {'EM1': c in em1_cats, 'EM2-MF-0': c in D.DOMAINS or c == 'crypto', 'C1': c == 'pop-culture'}
    cover = {'EM1 or EM2-MF-0': {c: model_coverage(by[c], 'EM1', horizons) for c in CATEGORIES if by[c]},
             'C1': {'pop-culture': model_coverage(by['pop-culture'], 'C1', ('24h', '7d'))}}
    modelled = [r for r in every if r['category'] in em1_cats]
    cover['EM1 or EM2-MF-0']['all non-sport modelled'] = model_coverage(modelled, 'EM1', horizons)
    o = freshness['overall']
    recorded = 1 - o['tokens_with_no_row_in_window']
    pooled = cover['EM1 or EM2-MF-0']['all non-sport modelled']
    return {
        'id': 'CONTINUOUS-2 applicability', 'generated_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'),
        'sample': 'A and A2 development markets, non-sport, start date known, ended before the sealed floor; a tag-and-day sample, '
                  'not the live universe',
        'intervals_hours_before_scheduled_end': intervals, 'category_matrix': matrix,
        'inputs': {'EM1': ['book midpoint in [0.02, 0.98]', 'category (training rule)', 'scheduled end', 'age at least 1 day'],
                   'EM2-MF-0': ['book midpoint', 'domain (crypto needs the start date)', 'scheduled end', 'age at least 1 day'],
                   'C1': ['book midpoint', 'pop-culture', 'scheduled end', 'age at least 1 day'],
                   'EM2-MF-A, EM2-MF-AX': ['seven days of trade-price features: not collected'],
                   'W1': ['archived weather forecast: not wired']},
        'coverage': cover,
        'random_instant_share_with_data': {
            'note': 'time share in a window, times the share of sampled books the provider had rows for, times a fresh-quote share; '
                    'the three come from different samples and are multiplied as if independent, which is an assumption',
            'window_time_share': pooled['share_of_live_time_in_a_window'], 'books_with_rows': recorded,
            'books_with_quote_within_60s': o['tokens_within_60s'],
            'product': pooled['share_of_live_time_in_a_window'] * o['tokens_within_60s']}}


def campaign_counts() -> dict:
    """Counts only, from the replayed instants of the daily campaign."""
    days = []
    for path in sorted((CAMPAIGN / 'data/vike_expanded/replay/instants').glob('*.json')):
        j = json.loads(path.read_text())
        if j.get('verdict') != 'replay':
            continue
        row = {'date': j['date'], 'scored_contracts': j['counts']['coverage']['scored'], 'models': {}}
        for model in ('EM1', 'EM2-MF-0', 'C1'):
            sigs = [s for k, v in j['signals'].items() if k.split('|')[1] == model for s in v]
            fill = [s for s in sigs if s['status'] == 'fillable']
            row['models'][model] = {'signals': len(sigs), 'fillable': len(fill),
                                    'fillable_events': len({s['event_id'] for s in fill})}
        days.append(row)
    scored = sum(d['scored_contracts'] for d in days)
    total = {m: {k: sum(d['models'][m][k] for d in days) for k in ('signals', 'fillable', 'fillable_events')}
             for m in ('EM1', 'EM2-MF-0', 'C1')}
    return {'instants': len(days), 'scored_contracts': scored, 'by_instant': days, 'total': total,
            'fillable_per_scored_contract': {m: total[m]['fillable'] / scored for m in total},
            'fillable_events_per_fillable': {m: total[m]['fillable_events'] / total[m]['fillable'] for m in total if total[m]['fillable']}}


# Assumptions of each scenario. None is a measurement of the future. `quote_ok`: at a look, a recorded book has a current quote
# (the pilot measured the share within 60 s among recorded books, reported beside it).
SCENARIOS = {
    'low':    {'markets_monitored': 1000, 'signal_rate': 0.01, 'quote_ok': 0.6, 'events_per_position': 0.4, 'settled': 0.8},
    'middle': {'markets_monitored': 2000, 'signal_rate': 0.03, 'quote_ok': 0.7, 'events_per_position': 0.6, 'settled': 0.85},
    'high':   {'markets_monitored': 4000, 'signal_rate': 0.05, 'quote_ok': 0.8, 'events_per_position': 0.8, 'settled': 0.9},
}
PRICE_USD, PRICE_WITH_VAT = 29.0, 34.8
MINIMUM = {'settled_positions': 200, 'event_clusters': 100}
REQUESTS_PER_MONTH, REQUESTS_PER_DAY, DOWNLOAD_PER_DAY, PER_REQUEST = 45_000, 1500, 1e9, 100
LOOK_EVERY_MIN = 2
DESIGNS = ('sweep_everything', 'read_only_open_windows')


def economics(apps: dict, freshness: dict, counts: dict) -> dict:
    pooled = apps['coverage']['EM1 or EM2-MF-0']['all non-sport modelled']
    r, in_window = pooled['windows_per_live_market_day'], pooled['share_of_live_time_in_a_window']
    mix = pooled['share_of_markets_reaching_horizon']
    rounds = freshness['per_round']
    recorded_tokens = freshness['tokens'] * (1 - freshness['overall']['tokens_with_no_row_in_window'])
    per_token_10min = sum(x['bytes'] for x in rounds) / len(rounds) / recorded_tokens

    def seen(interval_min: float) -> float:
        """Share of model windows that receive at least one look."""
        return sum(n * min(1.0, HORIZONS[h] / 12 / 60 / interval_min) for h, n in mix.items()) / sum(mix.values())

    out = {}
    for design in DESIGNS:
        for name, s in SCENARIOS.items():
            n = s['markets_monitored']
            if design == 'sweep_everything':
                by_download = DOWNLOAD_PER_DAY / (PER_REQUEST * per_token_10min)
                requests_day = min(REQUESTS_PER_MONTH / 30, by_download)
                interval = 1440 / (requests_day / (n * 2 / PER_REQUEST))
                watched, window_seen = n, seen(interval)
                download_day = requests_day * PER_REQUEST * per_token_10min
            else:                      # each row read once: contiguous increments for the books inside a window
                per_book_day = per_token_10min * 144
                by_download = DOWNLOAD_PER_DAY / (per_book_day * 2 * in_window)
                by_requests = REQUESTS_PER_DAY * LOOK_EVERY_MIN / 1440 * PER_REQUEST / (2 * in_window)
                watched, interval, window_seen = min(n, by_download, by_requests), LOOK_EVERY_MIN, 1.0
                requests_day = math.ceil(watched * 2 * in_window / PER_REQUEST) * 1440 / LOOK_EVERY_MIN
                download_day = watched * 2 * in_window * per_book_day
            windows_month = watched * r * 30
            evaluated = windows_month * window_seen * s['quote_ok']
            positions = evaluated * s['signal_rate']              # one model, one account: a market is held once
            settled, clusters = positions * s['settled'], positions * s['events_per_position']
            out[f'{design}|{name}'] = s | {
                'markets_watched': watched, 'minutes_between_looks': interval, 'share_of_windows_seen': window_seen,
                'market_windows_evaluated': evaluated, 'paper_acquisitions_per_month': positions, 'settled_positions': settled,
                'event_clusters': clusters,
                'minimum_sample_reached': settled >= MINIMUM['settled_positions'] and clusters >= MINIMUM['event_clusters'],
                'requests_per_month': requests_day * 30, 'download_gb_month': download_day * 30 / 1e9,
                'storage_gb_month_compressed': download_day * 30 * (27 / 314) / 1e9,
                'usd_per_evaluated_market_window': PRICE_WITH_VAT / evaluated if evaluated else None,
                'usd_per_simulated_acquisition': PRICE_WITH_VAT / positions if positions else None}
    mid = SCENARIOS['middle']
    needed = max(MINIMUM['settled_positions'] / mid['settled'], MINIMUM['event_clusters'] / mid['events_per_position'])
    needed_n = needed / (r * 30 * mid['quote_ok'] * mid['signal_rate'])
    return {'id': 'CONTINUOUS-2 economics', 'windows_per_live_market_day': r, 'share_of_time_in_a_window': in_window,
            'decoded_bytes_per_recorded_book_10min': per_token_10min, 'price_usd': PRICE_USD, 'price_with_20pct_vat_usd': PRICE_WITH_VAT,
            'minimum': MINIMUM, 'scenarios': out, 'markets_needed_if_every_window_is_seen_at_middle_rates': needed_n,
            'download_needed_for_them_gb_month': needed_n * 2 * in_window * per_token_10min * 144 * 30 / 1e9,
            'campaign_counts_for_reference': counts,
            'limits': {'requests_per_month': REQUESTS_PER_MONTH, 'download_bytes_per_day': DOWNLOAD_PER_DAY,
                       'project_download_ceiling_gb': 50, 'look_every_minutes': LOOK_EVERY_MIN}}


def pct(x) -> str:
    return 'n/a' if x is None else f'{100 * x:.1f}%'


def freshness_md(f: dict) -> str:
    o = f['overall']
    ages = lambda a: 'n/a' if not a else ' / '.join(f"{a[k]:.1f}" for k in ('p25', 'p50', 'p75', 'p90', 'p95'))
    cov = lambda v: (f"| {v['token_observations']} | {pct(v['tokens_within_10s'])} | {pct(v['tokens_within_30s'])} | "
                     f"{pct(v['tokens_within_60s'])} | {pct(v['both_books_within_60s'])} | {pct(v['tokens_with_no_row_in_window'])} |")
    delays = [r['delay_upper_bound_s'] for r in f['per_round']]
    late = [r['recheck'] for r in f['per_round']]
    venue = f['per_round'][-1]['venue_to_recorder_ms']
    lines = [
        '# Vike freshness pilot (FRESHNESS-PILOT-2)', '',
        f"Generated by `scripts/continuous2_analysis.py` from `freshness_results.json`. Data {f['data_credit']}.",
        f"Sample drawn {f['sample_drawn_utc']}: {f['markets']} markets, {f['tokens']} outcome books, {f['rounds']} rounds, one evening.",
        'One time of day and eight topic words: this is a measurement of a source, not of the whole universe.', '',
        '## Transmission delay (how late the provider is)', '',
        f"* Newest row's age at retrieval, per round, in seconds: {', '.join(f'{d:.1f}' for d in delays)}. The provider's delay is at most this.",
        f"* In the overlapping minute, the second read 30 s later had {sum(x['late_rows'] for x in late)} rows the first had not "
        f"(the first had {sum(x['rows_in_overlap_first'] for x in late):,}); the slowest took more than "
        f"{max(x['max_late_delay_exceeds_s'] or 0 for x in late):.1f} s to become readable. Rows that vanished: "
        f"{sum(x['vanished_rows'] for x in late)}.",
        f"* Venue stamp to recorder receipt (ms): median {venue['p50']}, p99 {venue['p99']}, worst {venue['max']}.", '',
        '## Age of the latest update (how quiet the market is)', '',
        '| | p25 / p50 / p75 / p90 / p95, seconds | observations |', '|---|---|---:|',
        f"| latest quote | {ages(o['quote_age_s'])} | {o['quote_age_s']['n']} of {o['token_observations']} |",
        f"| latest full book snapshot | {ages(o['book_snapshot_age_s'])} | {o['book_snapshot_age_s']['n']} of {o['token_observations']} |", '',
        'Ages are of observations that had a row in the 10-minute window.', '',
        '## Coverage (silent books counted)', '',
        '| Group | Book observations | quote 10 s | 30 s | 60 s | both books 60 s | no row in 10 min |', '|---|---:|---:|---:|---:|---:|---:|',
        '| all ' + cov(o), '| category verified ' + cov(f['verified_category_only'])]
    for title, key in (('topic', 'by_topic'), ('time left', 'by_time_left'), ('activity', 'by_activity')):
        lines += [f'| {title}: {name} ' + cov(v) for name, v in f[key].items()]
    d = o
    lines += [
        '', '## Depth', '',
        f"* Books with a verified depth and a quote at most 60 s old: {pct(d['tokens_with_verified_depth_within_60s'])} of observations.",
        f"* Shares at the best ask among them: p10 {d['best_ask_shares']['p10']:.0f}, median {d['best_ask_shares']['p50']:.0f}, "
        f"p90 {d['best_ask_shares']['p90']:.0f}. At least 5 shares: {pct(d['best_ask_at_least_5_shares'])}.",
        f"* Rows in the window but no snapshot (a quote without depth): {pct(d['tokens_with_rows_but_no_snapshot'])}.", '',
        '## Silence or an interrupted recording?', '',
        f"* Silent book observations: {f['silent_token_observations']['n']}. With any status row: "
        f"{f['silent_token_observations']['with_a_status_row']}. **They cannot be told apart from books that are not recorded.**",
        f"* Status rows seen: {f['integrity'].get('status:gap_start', 0)} gap starts, {f['integrity'].get('status:live_resume', 0)} resumes. "
        f"Sequence jumps inside answers: {f['integrity']['seq_jumps']} of {f['integrity']['seq_pairs']} pairs; duplicates: {f['integrity']['duplicates']}.", '',
        '## `/orderbook` returns old states without saying so', '']
    for p in f['orderbook_probes'] or []:
        lines.append(f"* {p['kind']} book ({p['rows_in_last_window']} rows in the last window): state returned is "
                     f"{p['as_of_age_s']:,.0f} s old ({p['as_of_age_s'] / DAY:.1f} days).")
    q = f['requests']
    lines += ['', '## Cost of the pilot', '',
              f"* {q['sent']} requests of {q['cap']} allowed, {q['bytes'] / 1e6:.1f} MB decoded, statuses {q['statuses']}.",
              f"* Shared daily quota: {q['quota_remaining_first']} after the first request, {q['quota_remaining_last']} after the last "
              '(of 400). The provider figure does not fall one by one, so it is accurate only to a few requests.']
    return '\n'.join(lines) + '\n'


def applicability_md(a: dict) -> str:
    lines = ['# Which frozen models can be applied, where and when', '',
             'Generated by `scripts/continuous2_analysis.py` from `applicability.json`.', '',
             '## Exact intervals (hours before the scheduled end)', '',
             'Outside these intervals no frozen model is defined. "Scheduled end" is not the resolution time.', '',
             '| Horizon | EM1 and EM2-MF-0 | C1 |', '|---|---|---|']
    iv = a['intervals_hours_before_scheduled_end']
    span = lambda x: f'{x[0]:g} to {x[1]:g}'
    for h in iv['EM1']:
        lines.append(f"| {h} | {span(iv['EM1'][h])} | {span(iv['C1'][h]) if h in iv['C1'] else 'no'} |")
    lines += ['', '## By category', '', '| Category | EM1 | EM2-MF-0 | C1 |', '|---|---|---|---|']
    for c, row in a['category_matrix'].items():
        lines.append(f"| {c} | " + ' | '.join('yes' if row[m] else 'no' for m in ('EM1', 'EM2-MF-0', 'C1')) + ' |')
    lines += ['', 'Sports and esports are excluded. EM2 crypto needs the market start date, which the Vike route does not give.',
              '', '## Inputs', ''] + [f"* **{m}**: {', '.join(v)}." for m, v in a['inputs'].items()]
    lines += ['', '## How much of a market\'s life is covered', '', a['sample'] + '.', '',
              '| Category | Markets | Ever in a window | Share of live time in a window | If any time from 1 h to 30 d were valid | Windows per market-day |',
              '|---|---:|---:|---:|---:|---:|']
    for name, x in a['coverage']['EM1 or EM2-MF-0'].items():
        lines.append(f"| {name} | {x['markets']} | {pct(x['share_ever_in_a_window'])} | {pct(x['share_of_live_time_in_a_window'])} | "
                     f"{pct(x['share_of_live_time_if_any_horizon_1h_to_30d'])} | {x['windows_per_live_market_day']:.3f} |")
    c1 = a['coverage']['C1']['pop-culture']
    lines.append(f"| C1, pop-culture | {c1['markets']} | {pct(c1['share_ever_in_a_window'])} | {100 * c1['share_of_live_time_in_a_window']:.3f}% | "
                 f"n/a | {c1['windows_per_live_market_day']:.3f} |")
    r = a['random_instant_share_with_data']
    lines += ['', '## At a random instant, with this provider', '',
              f"* In a model window: {pct(r['window_time_share'])} of market time.",
              f"* Books for which the pilot found rows: {pct(r['books_with_rows'])}; a quote at most 60 s old: {pct(r['books_with_quote_within_60s'])}.",
              f"* Product: **{pct(r['product'])}** of market-instants could be scored. {r['note'].capitalize()}.",
              '', 'No claim of universal coverage can be made with these models.']
    return '\n'.join(lines) + '\n'


def economics_md(e: dict) -> str:
    lines = ['# Research economics', '', 'Generated by `scripts/continuous2_analysis.py` from `economics.json`. **Scenarios, not '
             'forecasts.** The scenarios were written after the pilot was seen. No profit is assumed or estimated: nothing measured so '
             'far shows that any model beats the market.', '',
             f"Both designs are inside the scanner's own limits: {e['limits']['requests_per_month']:,} requests a month and "
             f"{e['limits']['download_bytes_per_day'] / 1e9:.0f} GB of decoded download a day."]
    titles = {'sweep_everything': 'Design 1: sweep every watched market in turn (the planner as built)',
              'read_only_open_windows': f"Design 2: every {e['limits']['look_every_minutes']} minutes, read only the markets inside a model "
                                        'window (needs a planner change, not built)'}
    for design in DESIGNS:
        s = {k: e['scenarios'][f'{design}|{k}'] for k in SCENARIOS}
        line = lambda label, key, fmt: f'| {label} | ' + ' | '.join(fmt.format(s[k][key]) for k in s) + ' |'
        lines += ['', f'## {titles[design]}', '', '| | ' + ' | '.join(s) + ' |', '|---|' + '---:|' * len(s),
                  line('Assumed: markets to monitor', 'markets_monitored', '{:,}'),
                  line('Assumed: share of recorded books with a current quote at a look', 'quote_ok', '{:.0%}'),
                  line('Assumed: fillable signals per window evaluated', 'signal_rate', '{:.0%}'),
                  line('Assumed: event clusters per position', 'events_per_position', '{:.1f}'),
                  line('Assumed: share settled in time', 'settled', '{:.0%}'),
                  line('Markets the limits allow to watch', 'markets_watched', '{:,.0f}'),
                  line('Minutes between looks at a market', 'minutes_between_looks', '{:,.0f}'),
                  line('Model windows that get a look', 'share_of_windows_seen', '{:.0%}'),
                  line('Market windows evaluated a month', 'market_windows_evaluated', '{:,.0f}'),
                  line('Unique signals = paper acquisitions a month, one model', 'paper_acquisitions_per_month', '{:,.0f}'),
                  line('Settled positions', 'settled_positions', '{:,.0f}'), line('Event clusters', 'event_clusters', '{:,.0f}'),
                  line('Registered minimum sample reached', 'minimum_sample_reached', '{}'),
                  line('Requests a month', 'requests_per_month', '{:,.0f}'),
                  line('Download, GB a month (decoded)', 'download_gb_month', '{:.0f}'),
                  line('Storage, GB a month (compressed)', 'storage_gb_month_compressed', '{:.1f}'),
                  line('Subscription USD per market window evaluated', 'usd_per_evaluated_market_window', '{:.4f}'),
                  line('Subscription USD per paper acquisition', 'usd_per_simulated_acquisition', '{:.2f}')]
    lines += ['', f"* One subscription month: USD {e['price_usd']:.0f}, USD {e['price_with_20pct_vat_usd']:.2f} with 20% VAT (assumption).",
              f"* Windows per live market-day, measured on development data: {e['windows_per_live_market_day']:.3f}.",
              f"* If every window were seen, the middle rates need about **{e['markets_needed_if_every_window_is_seen_at_middle_rates']:,.0f} "
              f"markets** for a month, about {e['download_needed_for_them_gb_month']:.0f} GB decoded. The project ceiling is "
              f"{e['limits']['project_download_ceiling_gb']} GB in total, of which about 6 GB is used.",
              f"* A 10-minute window of one recorded book is {e['decoded_bytes_per_recorded_book_10min'] / 1000:.0f} kB. Download, not the "
              'request allowance, is what binds.', '',
              '## What the daily campaign produces today (counts only, for scale)', '',
              f"{e['campaign_counts_for_reference']['instants']} replayed instants, "
              f"{e['campaign_counts_for_reference']['scored_contracts']} scored contracts (weather and culture only).", '',
              '| Model | Signals | Fillable | Fillable per scored contract |', '|---|---:|---:|---:|']
    c = e['campaign_counts_for_reference']
    for m, t in c['total'].items():
        lines.append(f"| {m} | {t['signals']} | {t['fillable']} | {pct(c['fillable_per_scored_contract'][m])} |")
    lines += ['', CREDIT]
    return '\n'.join(lines) + '\n'


CREDIT = 'Contains aggregates derived from data (c) Vike (vike.io).'


def capacity_md(f: dict, e: dict) -> str:
    """Provider limits (from the pages listed in providers.md) combined with the volume the pilot measured."""
    books = f['tokens'] * (1 - f['overall']['tokens_with_no_row_in_window'])
    rows_min = sum(x['rows'] for x in f['per_round']) / len(f['per_round']) / books / 10
    kb = e['decoded_bytes_per_recorded_book_10min'] / 1000
    share, markets = e['share_of_time_in_a_window'], 2000
    sweep_gb = markets * 2 * kb / 1e6
    every = lambda per_day, per_sweep: 1440 / (per_day / per_sweep)
    stream_gb_day = lambda n: n * 2 * kb * 144 / 1e6
    lines = [
        '# Monthly capacity, estimated', '',
        'Generated by `scripts/continuous2_analysis.py`. Limits are the providers\' statements; volume is from the pilot '
        f'({rows_min:.0f} rows a minute and {kb:.0f} kB per 10 minutes for a recorded book; one evening). "Recorded" means the '
        'provider had rows for it.', '',
        f"Reference: {markets:,} recorded markets, {share:.1%} of them inside a model window at a time (about {markets * share:.0f}).", '',
        '| Provider | Stated limit | What it gives | Unsupported assumptions |', '|---|---|---|---|',
        f"| Vike Starter | 50,000 requests a month, 100 books a request | requests alone: all {markets:,} every "
        f"{every(50_000 / 30, markets * 2 / 100):.0f} min; but one sweep is {sweep_gb * 1000:.0f} MB, so 1 GB a day allows "
        f"{1 / sweep_gb:.1f} sweeps | that it goes on sale; that a paid key's delay equals the free key's |",
        f"| Vike Requests | 150,000 requests a month | requests alone: every {every(150_000 / 30, markets * 2 / 100):.0f} min; same "
        'download limit | same |',
        f"| Predexon Dev | 100 subscribed items | {100:.0f} markets at once, enough for the open windows of about "
        f"{100 / share:,.0f} markets if subscriptions follow the schedule; about {stream_gb_day(100):.1f} GB a day | item = market; "
        'book channel in this plan; dynamic subscriptions; message size like Vike rows; coverage |',
        f"| pmxt Starter | 250,000 credits, 0.1 a message | about {2_500_000 / (markets * 2 * rows_min):.0f} minutes of the "
        'reference set, and the stream cannot be narrowed to it | one message per row |',
        f"| Resolved Markets Scale | 500,000 credits, one market a request | all {markets:,} every {every(500_000 / 30, markets):.0f} "
        'min, if it had them; it lists 184 series | coverage of the reference set |',
        f"| PolyRouter | 100 requests a minute | all {markets:,} every {markets / 100:.0f} min at one market a request | batch size, "
        'depth, delay, terms, continuity |',
        f"| PolymarketData | 100 units a minute | all {markets:,} every {markets / 100:.0f} min at one unit a market | unit cost, delay |",
        '', f"The project allows {e['limits']['project_download_ceiling_gb']} GB of download in total. A month of the reference "
        f"set's open windows, read continuously, is about {stream_gb_day(markets * share) * 30:.0f} GB decoded.", '', CREDIT]
    return '\n'.join(lines) + '\n'


def readme_md(f: dict, a: dict, e: dict) -> str:
    delays = [r['delay_upper_bound_s'] for r in f['per_round']]
    late = [r['recheck']['max_late_delay_exceeds_s'] or 0 for r in f['per_round']]
    g1 = sum(d <= 10 for d in delays) >= 4 and max(late) <= 30
    mids = [v for k, v in e['scenarios'].items() if k.endswith('|middle')]
    g3 = any(v['minimum_sample_reached'] for v in mids)
    o = f['overall']
    tests = json.loads((OUT / 'test_results.json').read_text()) if (OUT / 'test_results.json').exists() else None
    lines = [
        '# CONTINUOUS-2: results for owner review', '',
        'Paper research only. The scanner is still disabled. Nothing was bought, no order exists, nothing was scheduled.', '',
        '## Recommendation: **NO GO**. Do not buy a subscription', '',
        'The three conditions were written and committed before any request ([freshness_plan.yaml](freshness_plan.yaml)).', '',
        '| Condition | Result |', '|---|---|',
        f"| G1: the provider delivers within 10 s | **{'met' if g1 else 'not met'}**: newest row {min(delays):.1f} to {max(delays):.1f} s "
        f"old in {len(delays)} rounds |",
        '| G2: a plan up to USD 50, on sale, gives current books for the non-sport set, with research terms | **not met**: '
        '[providers.md](providers.md) |',
        f"| G3: the middle scenario reaches the minimum sample in 30 days | **{'met' if g3 else 'not met'}**: "
        f"{max(v['settled_positions'] for v in mids):.0f} settled positions against 200 |", '',
        'G3 rests on scenarios written after the pilot. The answer does not depend on it: G2 fails on its own.', '',
        '## What the pilot showed', '',
        f"* Vike is not slow. Median age of the latest quote, where a book had rows: {o['quote_age_s']['p50']:.0f} s.",
        f"* Coverage is the problem. {o['tokens_with_no_row_in_window']:.0%} of sampled books had no row in ten minutes, and a silent "
        'book cannot be told apart from one that is not recorded.',
        f"* Quote at most 10 / 30 / 60 s old, over all sampled books: {o['tokens_within_10s']:.0%} / {o['tokens_within_30s']:.0%} / "
        f"{o['tokens_within_60s']:.0%}. Details: [freshness.md](freshness.md).",
        '* `/orderbook` hands out states that are days old without saying so.', '',
        '## Models', '',
        f"A frozen model applies during {a['coverage']['EM1 or EM2-MF-0']['all non-sport modelled']['share_of_live_time_in_a_window']:.1%} "
        f"of a market's life; counting what this provider records and keeps fresh, about "
        f"{a['random_instant_share_with_data']['product']:.1%} of market-instants. See [applicability.md](applicability.md) and the "
        'offline [proposal](horizon_model_proposal.md) for a continuous model.', '',
        '## Scanner', '',
        'Eleven defects fixed, with regression tests: [scanner_review.md](scanner_review.md). The most consequential: election and AI '
        'markets were never scored, and a fill could use a later book than the first.', '',
        '## Free next steps, each needing your word', '',
        '1. Ask Predexon the seven questions in [providers.md](providers.md).',
        '2. Ask Vike when Starter opens.',
        '3. Send the [permission request](permission_request_draft.md) to Polymarket.',
        '4. Approve the offline horizon-aware model study.', '',
        '## Daily campaign', '',
        'Not touched: see [campaign_check.md](campaign_check.md). The pilot used the shared quota and download ledger only.',
        '', CREDIT]
    if tests:
        lines += ['', '## Tests', '', f"Full suite: {tests['passed']} passed, {tests['failed']} failed, {tests['skipped']} skipped. "
                  f"{tests['how']}"]
    return '\n'.join(lines) + '\n'


def main() -> None:
    freshness = json.loads((OUT / 'freshness_results.json').read_text())
    apps = applicability(freshness)
    eco = economics(apps, freshness, campaign_counts())
    for name, obj, render in (('applicability', apps, applicability_md), ('economics', eco, economics_md)):
        (OUT / f'{name}.json').write_text(json.dumps(obj, indent=1, sort_keys=True) + '\n')
        (OUT / f'{name}.md').write_text(render(obj))
    (OUT / 'freshness.md').write_text(freshness_md(freshness))
    (OUT / 'capacity.md').write_text(capacity_md(freshness, eco))
    (OUT / 'README.md').write_text(readme_md(freshness, apps, eco))
    print((OUT / 'applicability.md').read_text())
    print((OUT / 'economics.md').read_text())


if __name__ == '__main__':
    main()
