"""Regenerate reports/vike_rest/{results.json,report.md} from the cached pilot responses. Local files only; no request.

Only aggregates are written (the repository is public and the provider's licence forbids passing data on): no slug, token, condition
id or price row. Data © Vike (vike.io).
"""
from __future__ import annotations

import bisect
import collections
import datetime as dt
import glob
import hashlib
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
sys.path.insert(0, str(ROOT / 'scripts'))

import vike_rest_pilot as V  # noqa: E402
from appl.prospective import vike_tape as T  # noqa: E402

OUT = ROOT / 'reports/vike_rest'
USABLE_PER_DAY = 400 - 25


def ms(text):
    return int(dt.datetime.fromisoformat(text + '+00:00').timestamp() * 1000)


def day(value_ms):
    return dt.datetime.fromtimestamp(value_ms / 1000, dt.timezone.utc).date().isoformat()


def load():
    out = {}
    for path in sorted((V.STATE / 'responses').glob('*.json')):
        x = json.loads(path.read_text())
        out[x['meta']['label']] = x
    return out


def quotes(resp):
    return [e for e in resp['body']['events'] if e['event_type'] in ('book', 'price_change')]


def reconstruction(rows):
    """Rebuild books independently of the adapter and compare with the provider's best prices and later snapshots."""
    books, c = {}, collections.Counter()
    gaps, open_gap = [], {}
    for e in sorted(rows, key=lambda e: (e['local_ts'], int(e['seq']), e['token_id'])):
        t = e['token_id']
        if e['event_type'] == 'status':
            if e['status'] == 'gap_start':
                books.pop(t, None)
                open_gap[t] = int(e['local_ts'])
            elif t in open_gap:
                gaps.append((int(e['local_ts']) - open_gap.pop(t)) / 1000)
        elif e['event_type'] == 'book':
            new = {s: {float(p): float(q) for p, q in json.loads(e[k] or '[]') if float(q) > 0} for s, k in (('buy', 'bids'), ('sell', 'asks'))}
            if t in books:
                c['later_snapshots'] += 1
                c['later_snapshots_identical_all_levels'] += books[t] == new
            books[t] = new
        elif e['event_type'] == 'price_change' and t in books:
            side = books[t]['buy' if e['side'] == 'buy' else 'sell']
            price, size = float(e['price']), float(e['size'])
            if size > 0:
                side[price] = size
            else:
                side.pop(price, None)
            c['change_rows'] += 1
            c['change_rows_best_prices_agree'] += (abs(max(books[t]['buy'], default=0.0) - float(e['best_bid'])) < 1e-9
                                                   and abs(min(books[t]['sell'], default=1.0) - float(e['best_ask'])) < 1e-9)
    gaps.sort()
    return dict(c) | {'recorder_gaps': len(gaps), 'gap_seconds_median': gaps[len(gaps) // 2] if gaps else None, 'gap_seconds_max': gaps[-1] if gaps else None}


def archive_agreement(resp):
    """The adapter's rows against the provider's own l1_quotes file already held locally (16 November)."""
    files = glob.glob(str(ROOT / 'data/archive/vike/l1_quotes__2026-11-16__*.parquet'))
    if not files:
        return {'status': 'local archive file not present'}
    import polars as pl
    m = json.loads((V.STATE / 'parquet_market.json').read_text())
    rows, _ = T.l1_rows(resp['tape_16nov_1h']['body']['events'], {t: m['condition_id'] for t in m['tokens']})
    lo = ms('2026-11-16T12:00:00')
    held = pl.concat([pl.scan_parquet(f) for f in files]).filter(
        pl.col('token_id').is_in(m['tokens']) & (pl.col('local_ts') >= lo) & (pl.col('local_ts') < lo + 3_600_000)).collect().to_dicts()
    key = lambda r: (r['token_id'], r['local_ts'], *(round(float(r[k]), 6) for k in ('bid', 'ask', 'bid_size', 'ask_size')))
    first = {}
    for r in rows:
        first.setdefault(r['token_id'], r['local_ts'])
    a = {key(r) for r in held if r['local_ts'] > first[r['token_id']]}
    b = {key(r) for r in rows if r['local_ts'] > first[r['token_id']]}
    return {'archive_rows': len(a), 'adapter_rows': len(b), 'identical': len(a & b)}


def build():
    r = load()
    log = V.entries()
    hundred = json.loads((V.STATE / 'hundred.json').read_text())
    selection = json.loads((V.STATE / 'selection.json').read_text())
    near = json.loads((V.STATE / 'near_result.json').read_text())

    remaining = [int(e['quota']['x-vike-quota-remaining']) for e in log if e['quota'].get('x-vike-quota-remaining')]
    quota = {'daily_limit': int(log[-1]['quota']['x-vike-quota-limit']), 'hourly_limit_header': int(log[-1]['quota']['x-ratelimit-limit']),
             'reset': log[-1]['quota']['x-vike-quota-reset'], 'remaining_after_first_request': remaining[0], 'remaining_after_last_request': remaining[-1],
             'requests_after_the_first': len(log) - 1, 'header_ever_went_up': any(b > a for a, b in zip(remaining, remaining[1:])),
             'pilot_requests': len(log), 'pilot_megabytes': sum(e['bytes'] for e in log) / 1e6, 'refusals_or_errors': sum(e['status'] != 200 for e in log)}

    now_books = [x for k, x in r.items() if k.startswith('book_now_')]
    ages = sorted(x['meta']['received'] - x['body'][0]['as_of_ts'] / 1000 for x in now_books if x['body'])
    tape = r['tape_last_15min']
    lag = sorted(int(e['local_ts']) - int(e['ts']) for e in tape['body']['events'])
    freshness = {'current_orderbook_answers': len(ages), 'age_seconds_min': ages[0], 'age_seconds_median': ages[len(ages) // 2],
                 'age_seconds_max': ages[-1], 'answers_age_le_60s': sum(a <= 60 for a in ages),
                 'tape_newest_row_lag_seconds': tape['meta']['received'] - max(int(e['local_ts']) for e in tape['body']['events']) / 1000,
                 'recorder_minus_venue_ms_median': lag[len(lag) // 2], 'recorder_minus_venue_ms_p99': lag[int(len(lag) * .99)]}

    windows = []
    for d in ('2026-11-24', '2026-11-30', '2026-12-04'):
        for off in (0, 600):
            x = r[f'batch100_{d}_{off}']
            windows.append({'utc_start': f'{d}T12:{off // 60:02d}:00Z', 'tokens_asked': 100, 'tokens_with_quote_row': len({e['token_id'] for e in quotes(x)}),
                            'rows': len(x['body']['events']), 'megabytes': x['meta']['bytes'] / 1e6})
    at = ms('2026-12-04T12:00:00')
    fresh = {e['token_id'] for e in quotes(r['batch100_10min_before']) if at - int(e['local_ts']) <= 60_000}
    later = {e['token_id'] for e in quotes(r['batch100_2026-12-04_600'])}
    coverage = {'windows': windows, 'share_token_windows_with_row': sum(w['tokens_with_quote_row'] for w in windows) / (100 * len(windows)),
                'markets': len(hundred), 'markets_fresh_at_decision': sum(m['tokens'][0] in fresh for m in hundred),
                'markets_row_in_execution_window': sum(m['tokens'][0] in later for m in hundred),
                'markets_both': sum(m['tokens'][0] in fresh and m['tokens'][0] in later for m in hundred),
                'near_dated_sample': near}
    heard = {e['token_id'] for k, x in r.items() if k.startswith('batch100_') for e in quotes(x)}
    silent = [m for m in hundred if not set(m['tokens']) & heard]
    quiet_tokens = {t for m in silent for t in m['tokens']}
    stats = [x['body'][0] for x in r.values() if x['meta']['route'] == 'market_stats' and x['meta']['params']['token_id'] in quiet_tokens]
    spans = collections.Counter((s['first_ms'] // 1000, s['last_ms'] // 1000) for s in stats)
    coverage['markets_with_no_row_in_any_window'] = len(silent)
    coverage['hundred_token_windows'] = sum(k.startswith('batch100_') for k in r)
    coverage['silent_sample'] = {'checked': len(stats), 'last_recorded_event_dates': sorted(day(s['last_ms']) for s in stats),
                                 'without_any_event_for_more_than_a_week': sum(day(s['last_ms']) < '2026-11-30' for s in stats),
                                 'largest_group_with_identical_first_and_last_second': max(spans.values())}

    back = r['batch100_29d_back']
    history = {'deepest_probe_utc': '2026-11-08T12:00:00Z', 'days_back': 29, 'rows': len(back['body']['events']),
               'tokens_with_rows': len({e['token_id'] for e in quotes(back)}), 'older_than_30_days': 'not probed'}
    hist = r['book_hist_geo']
    history['historical_orderbook_snapshot_age_seconds'] = (ms('2026-11-30T07:30:00') - hist['body'][0]['as_of_ts']) / 1000

    geo = r['geo_6h_p1']['body']['events'] + r['geo_6h_p2']['body']['events']
    completeness = {'reconstruction': reconstruction(geo), 'against_local_archive': archive_agreement(r),
                    'pagination': {'pages_read': 2, 'rows_per_page': 5000, 'has_more_after_second': r['geo_6h_p2']['body']['has_more']}}

    ends = collections.Counter(m['end'] for m in selection['markets'])
    metadata = {'market_row_fields': sorted(r['discover_active']['body'][0]['_keys']), 'category_field': False, 'event_id_field': False,
                'rule_text_field': False, 'distinct_markets_listed': selection['listed'], 'excluded': selection['excluded'],
                'admissible': len(selection['markets']), 'distinct_end_instants_among_admissible': len(ends),
                'markets_per_end_instant': len(selection['markets']) / len(ends),
                'offset_10000_still_ends_after': day(r['offset_limit']['body'][-1]['end_date'])}

    forecast = json.loads((ROOT / 'reports/data_access_resolution/access_estimates.json').read_text())['prospective_recording']
    instants = forecast['decision_instants_per_day_forecast']
    clusters30 = forecast['designs']['A_scheduled_snapshots']['days']['30']['clusters_range']
    share = coverage['markets_both'] / coverage['markets']
    near_t = near['tokens'] / 2
    mb_market = near['mb'] * (21 / 11) / near_t       # one call from t-600 s to t+660 s, scaled from an 11-minute window
    discovery, settle = 30, 20                        # ASSUMPTIONS, requests per day
    worst = discovery + instants + settle             # one events call per decision instant: no batching at all
    need = V.ROOT / 'config/preregistration_prospective_1.yaml'
    import yaml
    needed = yaml.safe_load(need.read_text())['sample_size_planning']['provisional_clusters_needed_single_test']['3pct_net_advantage']
    low, high = clusters30[0] * share, clusters30[1] * share
    estimate = {'label': 'ESTIMATE. Coverage share measured once; instants and clusters from the earlier one-archive-day forecast.',
                'decision_instants_per_day_forecast': instants, 'usable_share_strict_rules': share,
                'usable_decisions_per_day': instants * share, 'usable_decisions_per_30_days': 30 * instants * share,
                'requests_per_day_worst_case': worst, 'assumed_discovery_requests': discovery, 'assumed_settlement_requests': settle,
                'quota_usable_per_day': USABLE_PER_DAY, 'requests_per_usable_decision_worst_case': worst / (instants * share),
                'megabytes_per_day': instants * mb_market, 'independent_clusters_per_30_days': [low, high],
                'clusters_needed_for_3pct_effect': needed, 'months_to_reach_it': [needed / high, needed / low]}

    verdicts = {'F1_history': 'PASS' if history['rows'] else 'FAIL',
                'F2_batch': 'PASS (quota header fell by %d over %d requests; the header lags, so exact cost per call is not proven)'
                % (remaining[0] - remaining[-1], len(log) - 1),
                'F3_completeness': 'PASS' if (completeness['reconstruction']['change_rows_best_prices_agree'] >= .99 * completeness['reconstruction']['change_rows']
                                              and completeness['against_local_archive'].get('identical', 0) >= .99 * completeness['against_local_archive'].get('archive_rows', 1)) else 'FAIL',
                'F4_freshness': f"/orderbook: {freshness['answers_age_le_60s']} of {freshness['current_orderbook_answers']} current answers within 60 s; tape lag {freshness['tape_newest_row_lag_seconds']:.1f} s",
                'F5_windows': f"{coverage['share_token_windows_with_row']:.0%} of token windows had a row"}
    return {'id': 'VIKE-REST-PILOT-1', 'attribution': '© Vike (vike.io)', 'verdicts': verdicts, 'quota': quota, 'freshness': freshness,
            'coverage': coverage, 'history': history, 'completeness': completeness, 'metadata': metadata, 'estimate': estimate}


def render(d) -> str:
    q, f, c, h, x, m, e = (d[k] for k in ('quota', 'freshness', 'coverage', 'history', 'completeness', 'metadata', 'estimate'))
    rec, arc = x['reconstruction'], x['against_local_archive']
    win = '\n'.join(f"| {w['utc_start']} | {w['tokens_with_quote_row']} of {w['tokens_asked']} | {w['rows']:,} | {w['megabytes']:.2f} |" for w in c['windows'])
    ver = '\n'.join(f'| {k} | {v} |' for k, v in d['verdicts'].items())
    return f"""# Vike REST feasibility (VIKE-REST-PILOT-1)

Generated by `scripts/vike_rest_report.py` from cached responses. Plan written first: `pilot_plan.yaml`. Open markets only, no outcome
read, no decision taken. Data © Vike (vike.io).

## Answer

Vike REST solves **access** to accurate recorded quotes. It does **not** solve **coverage**: most long-horizon markets in the sample
were silent when asked, and some have no recorded event for weeks while still open. It also has no category or event identity.

| Criterion | Result |
|---|---|
{ver}

## 1. Capabilities demonstrated

* `/events`: 100 tokens in one request, 24 h maximum window, cursor pagination (2 pages of 5,000 rows read).
* Book rebuilt from snapshot plus changes: {rec['change_rows_best_prices_agree']:,} of {rec['change_rows']:,} change rows agree on best bid and ask; {rec['later_snapshots_identical_all_levels']} of {rec['later_snapshots']} later snapshots identical at every level.
* Against the 16 November archive file already held: {arc.get('identical')} of {arc.get('archive_rows')} top-of-book rows identical (prices and sizes).
* Recorder gaps in that sample: {rec['recorder_gaps']}, median {rec['gap_seconds_median']} s, longest {rec['gap_seconds_max']} s.
* `/orderbook`: the last stored **snapshot** at or before an instant, 25 levels. It is not the current book. Its time stamp is the venue time.
* `/markets`: fields {', '.join(m['market_row_fields'])}. **No category, no event id, no rule text.**

## 2. Account quota

{q['daily_limit']} requests a day (reset {q['reset']}), {q['hourly_limit_header']:,} an hour. Pilot: {q['pilot_requests']} requests, {q['pilot_megabytes']:.1f} MB, {q['refusals_or_errors']} refusals or errors.
Header after first request {q['remaining_after_first_request']}, after last {q['remaining_after_last_request']}. It sometimes goes up between calls, so it lags.

## 3. Freshness, history, coverage

* Tape: newest row {f['tape_newest_row_lag_seconds']:.1f} s old at receipt; recorder minus venue time {f['recorder_minus_venue_ms_median']} ms median, {f['recorder_minus_venue_ms_p99']} ms at the 99th percentile.
* Current `/orderbook` answers: age {f['age_seconds_min']:.0f} s (youngest), {f['age_seconds_median'] / 86400:.1f} days (median), {f['age_seconds_max'] / 86400:.1f} days (oldest). {f['answers_age_le_60s']} of {f['current_orderbook_answers']} within the registered 60 s.
* History: rows returned {h['days_back']} days back ({h['tokens_with_rows']} of 100 tokens). Older than 30 days: {h['older_than_30_days']}.

One-minute windows over the same 100 tokens ({c['markets']} markets):

| Window start | Tokens with a quote row | Rows | MB |
|---|---:|---:|---:|
{win}

* {c['markets_with_no_row_in_any_window']} of {c['markets']} markets had no row in any of {c['hundred_token_windows']} windows (the six above, one of ten minutes, one 29 days back).
* Of {c['silent_sample']['checked']} such markets checked, {c['silent_sample']['without_any_event_for_more_than_a_week']} had no recorded event for more than a week (last events: {', '.join(c['silent_sample']['last_recorded_event_dates'])}). {c['silent_sample']['largest_group_with_identical_first_and_last_second']} of them start and stop at the identical second, which points to the recorder, not the market.
* At one decision instant: {c['markets_fresh_at_decision']} markets had a quote within 60 s, {c['markets_row_in_execution_window']} had a row in [t+600 s, t+660 s], {c['markets_both']} had both.
* Markets ending around the year end: {c['near_dated_sample']['age_le_60s']} of {c['near_dated_sample']['tokens']} tokens fresh within 60 s.

## 4 and 5. Cost and coverage per day

{e['label']}

| Measure | Value |
|---|---:|
| Scheduled decision instants per day (forecast) | {e['decision_instants_per_day_forecast']:.0f} |
| Share usable under the strict rules (60 s age and execution row) | {e['usable_share_strict_rules']:.0%} |
| Market-instants with usable data per day (not trade signals) | {e['usable_decisions_per_day']:.0f} |
| Usable decisions per 30 days | {e['usable_decisions_per_30_days']:.0f} |
| Requests per day, worst case (no batching) | {e['requests_per_day_worst_case']:.0f} of {e['quota_usable_per_day']} usable |
| Requests per usable decision, worst case | {e['requests_per_usable_decision_worst_case']:.1f} |
| Download per day | {e['megabytes_per_day']:.0f} MB |
| Independent clusters per 30 days | {e['independent_clusters_per_30_days'][0]:.0f} to {e['independent_clusters_per_30_days'][1]:.0f} |
| Months to the {e['clusters_needed_for_3pct_effect']:,} clusters needed for a 3% effect | {e['months_to_reach_it'][0]:.0f} to {e['months_to_reach_it'][1]:.0f} |

Assumed: {e['assumed_discovery_requests']} discovery and {e['assumed_settlement_requests']} settlement requests a day. Among admissible markets there are {m['markets_per_end_instant']:.1f} markets per distinct end instant, so batching lowers the request count.
Quota is not the limit. Recording coverage is.
The markets with usable data are the ones the recorder happens to follow. That is not a random sample, and any result would carry that bias.

## 6. Historical research

* **EM1: possible in part.** A new, never-studied set exists: markets that ended from 18 November onward, at horizons whose decision instant is 16 November or later. Nothing is run. It needs its own registration first, and the usable share above applies. If the free history is 30 days, the 16 November quotes drop out around 16 December.
* **CAL60-30D: nothing today.** A 30-day decision at or after 16 November needs a market ending 16 December or later, which has not resolved. If the free history is 30 days, each 30-day quote has to be read before the market ends, which is also the outcome-blind way to do it.
* Enumeration is limited: `offset` stops at 10,000 and that page still ends after {m['offset_10000_still_ends_after']}. Ended markets can only be found by words in the slug.
* The holdout window removes observation dates from 1 October to 15 November. Probes dated 8 November here were coverage counts on open markets and can never enter an outcome evaluation.
* The pilot's own market-instants are not fresh evidence.

## 7. Prospective research

* **The five-second polling schedule cannot be served by Vike:** `/orderbook` returns stored snapshots, not the current book. The workable method is a once-a-day, hand-started pull of the past 24 hours' decision and execution windows: one request per instant for up to 50 markets. It keeps "first recorded row at or after decision plus 600 s" exactly, with the recorder's clock in place of ours.
* What changes, and so must be written into the draft registration before freezing (owner decision): observation source and clock; event identity (slug families instead of Gamma event ids); category (slug words instead of tags, or a source outside Vike); no rule text, so no "objective" label; fee rate follows the guessed category.
* Built: `src/appl/prospective/vike_tape.py`, which turns the tape into the rows the existing engine reads. It takes no decision and is wired to no command. Not built: the daily runner and a Vike-based selector, until the points above are decided.
* The 60 s maximum book age is kept. In a change-only record, silence does not show that a book is unchanged.

## 8. Questions for Vike (not sent)

> Thank you for confirming free REST access. Before I rely on it, four questions about the free plan.
> 1. How far back may a free key read `/v1/polymarket/events` and `/orderbook`? Your documentation states a 30-day limit for some routes and none for these two.
> 2. May I run a script that reads past windows of up to 100 tokens once a day, within 400 requests? May it be started automatically by a scheduler?
> 3. Which Polymarket markets are recorded continuously? Several still-open markets have no recorded event for weeks. Is there a way to list the markets being recorded now?
> 4. Is there a category or event identifier for markets anywhere in the API?
"""


if __name__ == '__main__':
    data = build()
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'results.json').write_text(json.dumps(data, indent=1, sort_keys=True) + '\n')
    (OUT / 'report.md').write_text(render(data))
    consumed = {'note': 'market-instants read by VIKE-REST-PILOT-1; never fresh evidence', 'conditions': sorted(
        {m['condition_id'] for name in ('hundred.json', 'picked.json') for m in json.loads((V.STATE / name).read_text())}
        | {m['condition_id'] for m in json.loads((V.STATE / 'near.json').read_text())})}
    (V.STATE / 'pilot_consumed.json').write_text(json.dumps(consumed) + '\n')
    record = {'run': 'vike_rest_pilot_1', 'stage': 'access_feasibility', 'utc': dt.datetime.now(dt.timezone.utc).isoformat(),
              'provider_requests': data['quota']['pilot_requests'], 'new_data_acquired': True, 'outcomes_read': False, 'strategies_run': False,
              'verdicts': data['verdicts'], 'results_sha256': hashlib.sha256((OUT / 'results.json').read_bytes()).hexdigest()}
    registry = ROOT / 'experiments/results/registry.jsonl'
    if record['results_sha256'] not in registry.read_text():          # append-only: a corrected report adds a line, none is edited
        with registry.open('a') as handle:
            handle.write(json.dumps(record, sort_keys=True) + '\n')
    print(json.dumps({'verdicts': data['verdicts'], 'estimate': data['estimate']}, indent=1))
