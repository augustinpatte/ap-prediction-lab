"""The report of CONTINUOUS-5, generated from the pilot's local result files. Aggregates only: no market row or identifier.

Every figure in the text comes from `collect()`, which is also written to reports/continuous_5/results.json.
"""
from __future__ import annotations

import json
import math
import re
import statistics
from collections import Counter

import numpy as np
import polars as pl

from . import REPORTS, ROOT, STATE, acquire, analyze, remote

FUTURE_CATEGORIES = ('politics', 'economy', 'finance', 'tech')
UNUSED_FROM = '2026-11-17'
FORECAST_EVENTS_90D = (567, 2844)   # reports/data_access_resolution/decision_report.md: a forecast, not a count
Z = 2.8                             # two-sided 5% and 80% power
HOLM_TESTS = 16


def holm_factor(tests: int, alpha: float = 0.05) -> float:
    """Events needed for the strictest step of a Holm family, relative to one test."""
    n = statistics.NormalDist()
    return ((n.inv_cdf(1 - alpha / tests / 2) + n.inv_cdf(0.8)) / (n.inv_cdf(1 - alpha / 2) + n.inv_cdf(0.8))) ** 2


def events_needed(se: float, events: int, effect: float) -> int:
    return math.ceil(events * (Z * se / effect) ** 2)


def detectable(se: float, events: int, n: int) -> float:
    return Z * se * math.sqrt(events / n)


def payoff_detectable(price: float, n: int) -> float:
    """Smallest mean of (win minus price) that n independent one-per-event positions would show."""
    return Z * math.sqrt(price * (1 - price) / n)


def power_context() -> dict:
    d = json.loads((ROOT / 'reports/continuous_3/predictive_results.json').read_text())['exact_horizons']['against_market']
    return {'ct_events': d['CT-A']['log_loss']['event']['n_clusters'],
            'c1_walk_forward': round(d['C1-WF']['log_loss']['difference'], 4),
            'c1_events': d['C1-WF']['log_loss']['event']['n_clusters']}


def power() -> dict:
    d = json.loads((ROOT / 'reports/continuous_3/predictive_results.json').read_text())['primary']
    models = {m: {'events': v['n_events'], 'se': v['log_loss']['event']['se']} for m, v in d.items()}
    ref = models['CT-A']
    return {
        'source': 'reports/continuous_3/predictive_results.json, log loss difference, event-clustered standard errors',
        'holm_factor_16_tests': round(holm_factor(HOLM_TESTS), 2),
        'events_needed': {m: {str(e): events_needed(v['se'], v['events'], e) for e in (0.0027, 0.002, 0.001)}
                          for m, v in models.items()},
        'detectable_with_forecast_events': {str(n): round(detectable(ref['se'], ref['events'], n), 4) for n in FORECAST_EVENTS_90D},
        'payoff_detectable': {f'{p}': {str(n): round(payoff_detectable(p, n), 4) for n in (100, *FORECAST_EVENTS_90D)}
                              for p in (0.5, 0.9, 0.95)},
    }


def pool(manifest: dict) -> dict:
    """File sizes of the categories and dates whose quotes this project has never read."""
    sizes: dict = {}
    days = set()
    for e in manifest['categories']:
        if e['category'] in FUTURE_CATEGORIES and e['date'] >= UNUSED_FROM:
            days.add(e['date'])
            for stream, v in e['streams'].items():
                sizes[stream] = sizes.get(stream, 0) + v['bytes']
    return {'categories': list(FUTURE_CATEGORIES), 'from': min(days), 'to': max(days), 'days': len(days),
            'gigabytes': {k: round(v / 1e9, 2) for k, v in sorted(sizes.items())}}


def catalogue(manifest: dict) -> dict:
    """What can be downloaded: categories, streams and columns, and the median file size of a recent day."""
    recent = [e for e in manifest['categories'] if '2026-11-16' <= e['date'] <= '2026-12-08']
    sizes: dict = {}
    for e in recent:
        for stream, v in e['streams'].items():
            sizes.setdefault(e['category'], {}).setdefault(stream, []).append(v['bytes'])
    dates = sorted({e['date'] for e in manifest['categories']})
    return {'manifest_generated_at': manifest['generated_at'], 'first_date': dates[0], 'last_date': dates[-1],
            'categories': sorted({e['category'] for e in manifest['categories']}),
            'columns': {stream: [c['name'] for c in manifest['schema'][stream]] for stream in ('book_events', 'l1_quotes', 'trades')
                        if stream in manifest['schema']},
            'median_megabytes': {c: {stream: round(statistics.median(v) / 1e6, 1) for stream, v in by.items()}
                                 for c, by in sizes.items()}}


def resources(date: str) -> dict:
    last = [json.loads(p.read_text()) for p in sorted((STATE / 'files').glob('*/record.json'))]
    newest = max((r['estimate_after_footer'] for r in last), key=lambda e: e['cumulative_after'])
    return {'free_disk_bytes_after': newest['free_disk_after'], 'cumulative_download_bytes_after': newest['cumulative_after'],
            'active_storage_bytes_after': newest['active_storage_after']}


def campaigns() -> dict | None:
    path = STATE / 'results' / 'campaigns.json'
    return json.loads(path.read_text()) if path.exists() else None


def status_column_share() -> float:
    """Share of a full-depth file taken by the four columns that carry the gap markers, from the footers already read."""
    kept = total = 0
    reg = acquire.registration()
    for category in reg['requests']['categories']:
        folder = acquire.folder(reg['dates']['A'], 'book_events', category)
        record = json.loads((folder / 'record.json').read_text())
        meta = remote.parquet(remote.ChunkStore(folder / 'chunks', record['file_bytes'])).metadata
        for g in range(meta.num_row_groups):
            for c in range(meta.num_columns):
                column = meta.row_group(g).column(c)
                total += column.total_compressed_size
                kept += column.total_compressed_size * (column.path_in_schema in ('token_id', 'local_ts', 'event_type', 'status'))
    return round(kept / total, 3)


def identifiers(date: str, category: str) -> dict:
    """The market identifier of every trade row against the mapping known before the file was requested. The full-depth read
    took the token identifier only, so this is checked on the trades file."""
    known = {t: m['condition_id'] for m in analyze.markets_of(date, category) for t in m['tokens']}
    pairs = (pl.read_parquet(STATE / 'extract' / f'{date}__{category}__trades.parquet', columns=['token_id', 'condition_id'])
             .unique().rows())
    return {'token_market_pairs_in_trades': len(pairs), 'pairs_matching_earlier_metadata': sum(known.get(t) == c for t, c in pairs)}


def gaps(date: str, category: str) -> dict:
    """What follows each gap marker, and whether identifiers are consistent."""
    frame = pl.read_parquet(STATE / 'extract' / f'{date}__{category}__book_events.parquet',
                            columns=['token_id', 'local_ts', 'event_type', 'status'])
    token, kind, status, at = (frame[c].to_list() for c in ('token_id', 'event_type', 'status', 'local_ts'))
    waits, pending = [], []
    gap_count = 0
    for i, value in enumerate(status):
        if i and token[i] != token[i - 1]:
            waits += [math.inf] * len(pending)
            pending = []
        if value == 'gap_start':
            gap_count += 1
            pending.append(at[i])
        elif kind[i] == 'book':
            waits += [(at[i] - t) / 1000 for t in pending]
            pending = []
    waits += [math.inf] * len(pending)
    finite = [w for w in waits if math.isfinite(w)]
    return {'identifiers': identifiers(date, category), 'gap_markers': gap_count,
            'seconds_to_next_full_book': {q: round(float(np.quantile(finite, p)), 1) for q, p in (('p10', .1), ('p50', .5), ('p90', .9))},
            'never_before_end_of_day': len(waits) - len(finite)}


def transferred(date: str) -> list[dict]:
    reg = acquire.registration()
    out = []
    for category in reg['requests']['categories']:
        for stream in ('book_events', 'trades'):
            path = acquire.folder(date, stream, category) / 'record.json'
            if path.exists():
                r = json.loads(path.read_text())
                out.append({'category': category, 'stream': stream, 'file_bytes': r.get('file_bytes'),
                            'bytes_transferred': r['transferred_bytes'], 'seconds': r['seconds'],
                            'markets_taken': len(r['markets_taken']) or None,       # trades are filtered by the depth file's markets
                            'row_groups_read': len(r['row_groups_read'])})
    return out


def collect() -> dict:
    reg = acquire.registration()
    date = reg['dates']['A']
    result = json.loads((STATE / 'results' / f'{date}.json').read_text())
    events = [json.loads(x) for x in acquire.LOG.read_text().splitlines()]
    return {
        'id': 'CONTINUOUS-5', 'credit': '© Vike (vike.io)', 'label': 'technical feasibility, exploratory. No outcome read, no profit claimed',
        'dates': reg['dates'],
        'refusals': [{k: e.get(k) for k in ('utc', 'event', 'date', 'stream', 'category', 'detail')}
                     for e in events if e['event'] in ('refused', 'rest_refused')],
        'requests': dict(Counter(e['event'] for e in events)),
        'transferred': transferred(date),
        'criteria': result['criteria'], 'verdicts': result['verdicts'], 'post_hoc': result['post_hoc'],
        'exploratory': {p['category']: {'markets': p['markets'], **p['exploratory']} for p in result['categories']},
        'gaps': {c: gaps(date, c) for c in reg['requests']['categories']},
        'catalogue': catalogue(acquire.manifest()),
        'resources': resources(date),
        'campaigns': campaigns(),
        'power': power(), 'power_context': power_context(),
        'unused_pool': pool(acquire.manifest()) | {'status_columns_share_of_full_depth': status_column_share()},
    }


def _pct(x, digits: int = 1) -> str:
    return 'n/a' if x is None else f'{100 * x:.{digits}f}%'


def _cents(x) -> str:
    return 'n/a' if x is None else f'{100 * x:.1f}c'


def _sizes(table: dict) -> str:
    chosen = ('weather', 'pop-culture', 'politics', 'economy', 'finance', 'tech', 'geopolitics', 'sports', 'crypto')
    return '\n'.join(f"| {c} | " + ' | '.join(str(table[c].get(s, 'n/a')) for s in ('book_events', 'l1_quotes', 'trades')) + ' |'
                     for c in chosen if c in table)


def _campaigns(found: dict | None) -> str:
    if not found:
        return 'The campaign runs of the day had not been checked when this was generated.'
    return '\n'.join(f'* {line}' for line in found['lines'])


def evaluable() -> str:
    rows = [
        ('B0', 'price', 'yes', 'it is the benchmark', 'no trade by construction'),
        ('S0', 'price, hours to the end, market at least 24 h old', 'price yes; age from an earlier day\'s trades', 'yes', 'yes'),
        ('EM1', 'price, category, horizon label', 'price yes', 'yes', 'yes'),
        ('EM2-MF-0', 'price, category, horizon label (no history, despite the name)', 'price yes', 'yes', 'yes'),
        ('EM1-SPREAD1', 'EM1 plus the spread of the chosen side', 'yes, exactly', 'as EM1', 'yes'),
        ('W1', 'weather forecast and station history (not Vike)', 'price only', 'no unused weather day before 2027-02-06', 'same'),
        ('C1', 'price (culture only)', 'price yes', 'no unused culture day before 2027-02-06', 'same'),
        ('CT-A, CT-B, CT-C', 'price, hours to the end, category (CT-C)', 'price yes', 'yes, in supported cells', 'yes'),
        ('CT-D, CT-E', 'the above plus 8 days of trade history and sibling markets', 'needs 9 contiguous days of files',
         'not on two isolated days; yes with the subscription', 'CT-D yes, CT-E never (predictive only)'),
        ('FAV-90-99', 'price and ask', 'yes, exactly', 'not a model', 'yes'),
    ]
    head = '| Model | Inputs | From the files | Predictive test | Economic test |\n|---|---|---|---|---|\n'
    return head + '\n'.join('| ' + ' | '.join(r) + ' |' for r in rows)


def markdown(d: dict) -> str:
    c, ph, pw, up = d['criteria'], d['post_hoc'], d['power'], d['unused_pool']
    t8, t11 = c['T8_recorder_events'], c['T11_reproducible']
    moved = [r for r in d['transferred']]
    total_moved = sum(r['bytes_transferred'] for r in moved)
    full = sum(r['file_bytes'] for r in moved)
    ct = pw['events_needed']['CT-A']
    lo, hi = (str(n) for n in FORECAST_EVENTS_90D)
    kept = ph['book_kept_through_gaps']
    status_gb = round(up['gigabytes']['book_events'] * up['status_columns_share_of_full_depth'], 1)
    plan_gb = round(up['gigabytes']['l1_quotes'] + up['gigabytes']['trades'] + status_gb, 1)
    out = [f"""# CONTINUOUS-5: can Vike's historical files support honest execution research?

Data {d['credit']}, personal and non-commercial use. Aggregates only. Technical and exploratory: no outcome was read, no model was
scored, no profit is claimed. Generated by `scripts/files_pilot.py report` from local result files.

## Answer

1. **The data is usable for prices and quantities.** On {d['dates']['A']} (weather and pop-culture) every registered price and
   quantity check passed, and a second offline run gave the same result.
2. **It is usable with one serious condition.** The recorder reports very frequent gaps. Under the strict rule registered before
   looking (a gap voids the book until the next full snapshot), the book is known at only {_pct(t8['token_grid_points_known'])} of
   the query instants. A later, unregistered check suggests the rule is far too strict (section 4).
3. **Buy the $25 subscription now? No.** It would make a study of real trading costs possible. It would not make the small
   predictive effects of earlier work detectable (section 7), Vike's pricing page showed the add-on as "Opens soon" on the
   2026-12-06 reading, and the project rule is zero spend until the owner changes it.
4. **Direct Polymarket collection: keep it closed** (section 8).

## 1. What was obtained

Two dates were registered before any file request: {d['dates']['A']} (A) and {d['dates']['B']} (B). Both are technical dates for
good and can never be an independent test.

| Category | Stream | File size | Transferred | Markets | Row groups read |
|---|---|---|---|---|---|"""]
    for r in moved:
        out.append(f"| {r['category']} | {r['stream']} | {r['file_bytes'] / 1e6:.1f} MB | {r['bytes_transferred'] / 1e6:.1f} MB "
                   f"| {r['markets_taken'] if r['markets_taken'] is not None else 'n/a'} "
                   f"| {r['row_groups_read'] if r['row_groups_read'] is not None else 'n/a'} |")
    out.append(f"""
Best bid and ask files of {d['dates']['A']} were already on disk from an earlier study and reused after a checksum match.
Transferred {total_moved / 1e6:.0f} MB of {full / 1e6:.0f} MB by reading only the row groups and columns needed.

**Refusals** (HTTP 403; each recorded, latched and not retried):
""")
    out += [f"* {r['utc']}: {('REST /events route' if r['event'] == 'rest_refused' else 'file link')} "
            f"({r['category']}{', ' + r['date'] if r.get('date') else ''}), {r['detail']}" for r in d['refusals']]
    out.append(f"""
Date B was therefore never obtained. Its age (more than 14 days) does not explain the refusal. A possible reading is that the
December allowance was already partly used; it cannot be verified from here. The provider's own wording differs too: the archive
README says "2 dates a month", the pricing page "2 days" (read 2026-12-06), and Alexander's confirmation is two a month. **Question for Alexander:** which two dates are
counted on the account, is the allowance per calendar month, and why did `/v1/polymarket/events` answer 403 for a window of
{d['dates']['A']}?

## 2. The files

Streams: `book_events` (full depth: snapshots, level changes, trades, status rows), `l1_quotes` (best bid and ask with sizes, a
row only when the top changes), `trades`. Access: `GET /v1/polymarket/archive/url` with the API key returns a one-day signed link
that accepts partial reads. Partitions are by category and by UTC day of receipt (`local_ts`). The files contain token and market
identifiers but **no event identifier, question, end date, which token is Yes, or outcome**: those still come from the REST
metadata and from the chain.

`ts` is the venue's time, `local_ts` the recorder's receipt time. `seq` is the recorder's own count per token, **not a venue
sequence number**: it cannot prove that nothing was missed between the venue and the recorder.

Manifest of {d['catalogue']['manifest_generated_at']}: category partitions from {d['catalogue']['first_date']} to
{d['catalogue']['last_date']}; categories {', '.join(d['catalogue']['categories'])}. Before 2026-11-05 the provider documents
coverage of only the largest markets (75 to 82% of traded value).

Columns: `book_events`: {', '.join(d['catalogue']['columns']['book_events'])}. `l1_quotes`: {', '.join(d['catalogue']['columns']['l1_quotes'])}.
`trades`: {', '.join(d['catalogue']['columns']['trades'])}.

Median file size of one day, 2026-11-16 to 2026-12-08, in MB:

| Category | book_events | l1_quotes | trades |
|---|---|---|---|
{_sizes(d['catalogue']['median_megabytes'])}

## 3. Registered checks on {d['dates']['A']}

| Check | Result | Passed |
|---|---|---|
| T1 row counts match the manifest, target tokens found | {_pct(c['T1_integrity']['target_tokens_found'])} found | {c['T1_integrity']['pass']} |
| T2 timestamps inside the day, delay under 5 s | {_pct(c['T2_timestamps']['local_ts_in_day'])} and {_pct(c['T2_timestamps']['lag_within_5s'])} of {c['T2_timestamps']['rows']:,} rows | {c['T2_timestamps']['pass']} |
| T3 rebuilt top equals the stated best; crossed books | {_pct(c['T3_top_price_vs_stated']['share'], 4)}; {_pct(c['T3_top_price_vs_stated']['crossed'], 4)} | {c['T3_top_price_vs_stated']['pass']} |
| T4 rebuilt top price equals the next venue snapshot | {_pct(c['T4_top_price_vs_next_venue_snapshot']['share'])} of {c['T4_top_price_vs_next_venue_snapshot']['compared']:,} | {c['T4_top_price_vs_next_venue_snapshot']['pass']} |
| T5 rebuilt top sizes within 10% of it | {_pct(c['T5_top_size_vs_next_venue_snapshot']['within_10pct'])} (exact {_pct(c['T5_top_size_vs_next_venue_snapshot']['exact'])}) | {c['T5_top_size_vs_next_venue_snapshot']['pass']} |
| T6 full depth against the best bid and ask file | price {_pct(c['T6_l2_vs_l1']['price_equal'], 2)}, sizes {_pct(c['T6_l2_vs_l1']['sizes_within_10pct'], 2)} | {c['T6_l2_vs_l1']['pass']} |
| T7 the two tokens of a market mirror each other | {_pct(c['T7_mirror']['within_tick'])} | {c['T7_mirror']['pass']} |
| T8 recorder events (report only) | {t8['status_gap_start']:,} gap_start, {t8['status_live_resume']:,} live_resume, {t8['status_stale']} stale, {t8['seq_fall']} restarts, {t8['seq_jump']} counter jumps | report |
| T9 files against REST | not run: date B refused; the substitute (amendment A2) was refused too | not run |
| T11 reproducible, memory | identical; {t11['peak_memory_bytes'] / 1e9:.2f} GB peak, {max(t11['seconds']):.0f} s a pass | {t11['pass']} |

Registered verdicts: prices usable = **{d['verdicts']['prices_usable']}**, quantities usable = **{d['verdicts']['quantities_usable']}**.

Identifiers: """ + '; '.join(
        f"{k}: {v['identifiers']['pairs_matching_earlier_metadata']} of {v['identifiers']['token_market_pairs_in_trades']} "
        "token and market pairs in the trades file match the metadata held before the request" for k, v in d['gaps'].items()) + f""".
The full-depth read took the token identifier only. No file carries an event identifier.

Limits of these checks: one day, {sum(p['markets'] for p in d['exploratory'].values())} markets. T4 and T5 can only compare where
the book is known, so they are measured on the clean stretches. T6 compares two products of the same recorder and is not an
independent check. Nothing here checks the recorder against the exchange itself.

## 4. Gaps: the main weakness

| Category | Gap markers | Seconds to the next full book (p10 / median / p90) | Never before midnight |
|---|---|---|---|""")
    for k, v in d['gaps'].items():
        s = v['seconds_to_next_full_book']
        out.append(f"| {k} | {v['gap_markers']:,} | {s['p10']} / {s['p50']} / {s['p90']} | {v['never_before_end_of_day']:,} |")
    out.append(f"""
**Post hoc, decides nothing.** These were computed after the registered results were seen.

* Keeping the book through gap markers, it is known at {_pct(kept['token_grid_points_known'])} of the query instants (two-sided at
  {_pct(kept['two_sided'])}).
* Judged against the venue's next snapshot after a gap ({kept['snapshots_that_follow_a_gap']['compared']:,} cases): top price equal
  {_pct(kept['snapshots_that_follow_a_gap']['price_equal'])}, sizes within 10% {_pct(kept['snapshots_that_follow_a_gap']['size_within_10pct'])}.
* Using the recorder's stated best price and voiding it after a gap gives a top price at {_pct(ph['stated_top_price_void_after_gap']['60s'])}
  of instants when it must be under 60 s old.
* A check on the method: {ph['registered_rule_snapshots_without_a_same_instant_change']['compared']:,} of the
  {c['T4_top_price_vs_next_venue_snapshot']['compared']:,} comparisons of T4 and T5 involve no change stamped at the same instant as
  the snapshot, and those agree {_pct(ph['registered_rule_snapshots_without_a_same_instant_change']['size_exact'])} on exact size. The
  100% does not come from the comparison method.

A future study must choose its gap rule **before** looking at its own data, and report the strict rule as a sensitivity.

## 5. Executable prices and costs (exploratory, one day)

Spread and the price above the midpoint paid to buy a given amount at once, median. "Decision" rows are very few.

| Category | Spread median / p90 | $10 | $100 | $1000 | Midpoint against last trade, p90 |
|---|---|---|---|---|---|""")
    for k, v in d['exploratory'].items():
        cost = v['cost']
        out.append(f"| {k} | {_cents(v['spread']['p50'])} / {_cents(v['spread']['p90'])} "
                   + ''.join(f"| {_cents(cost[f'grid_{n}_usd_price_above_mid']['p50'])} " for n in (10, 100, 1000))
                   + f"| {_cents(v['abs_mid_minus_last_trade']['p90'])} |")
    out.append(f"""
What can be reconstructed: the best prices, the quantity at each level, the price of buying a given amount, and a fill at the
first book received ten minutes after a decision. What cannot: queue position, the effect of our own order, rejections, the
owner's real latency, fees actually charged, and anything during a gap.

The last column matters: every model was trained on last-trade prices, while a real decision sees a midpoint. The large cost of
$100 and $1000 also means that any result at one stake size says nothing about a larger one.

## 6. Which models can be evaluated on real quotes

{evaluable()}

Predictive evaluation (is the probability better than the price?) needs a midpoint and an outcome. Economic evaluation (does buying
make money?) also needs the ask, the size and a later fill. The files supply the quotes for both. Every model also needs the end
date, the token mapping and the outcome, which come from the REST metadata and the chain. No model was run on the pilot dates.

## 7. Design of a larger study (not started)

**Unused data.** {', '.join(up['categories'])}, {up['from']} to {up['to']} ({up['days']} days, growing daily): this project never read
their quotes, and the frozen models were fitted on markets before it. Weather and pop-culture have no unused day until the campaign
ends on 2027-02-05. 2026-07-25 to 09-30 is training material, 10-01 to 11-15 is the sealed holdout, and protected identities must be
excluded as in the earlier studies. Geopolitics has no supported model cell.

**Events.** They cannot be counted without metadata. An earlier forecast in this project is {lo} to {hi} event clusters in 90 days.

**Power** (from the standard errors actually measured in CONTINUOUS-3):

| Improvement in log loss to detect | 0.0027 | 0.002 | 0.001 |
|---|---|---|---|
| Events needed, one test (CT-A) | {ct['0.0027']:,} | {ct['0.002']:,} | {ct['0.001']:,} |

Strictest step of a {HOLM_TESTS}-test correction: multiply by {pw['holm_factor_16_tests']}. With {lo} events the smallest detectable
improvement is {pw['detectable_with_forecast_events'][lo]}; with {hi} it is {pw['detectable_with_forecast_events'][hi]}. CONTINUOUS-3
found no improvement of that size for its CT models on {d['power_context']['ct_events']:,} events. The one larger figure, the
culture model ({d['power_context']['c1_walk_forward']:+.4f} walk-forward on {d['power_context']['c1_events']} events), has an interval
that includes zero and is being tested by the running campaign.

| Net edge per share that would show (one position per event) | 100 events | {lo} | {hi} |
|---|---|---|---|""")
    for price, label in (('0.5', 'bought near 50c'), ('0.9', 'bought near 90c'), ('0.95', 'bought near 95c')):
        v = pw['payoff_detectable'][price]
        out.append(f"| {label} | {_cents(v['100'])} | {_cents(v[lo])} | {_cents(v[hi])} |")
    g = up['gigabytes']
    out.append(f"""
These assume a position in every event. A model that trades one event in ten needs ten times the events.

**Storage** for the {up['days']} unused days of the four categories: best bid and ask {g['l1_quotes']} GB, trades {g['trades']} GB, gap
markers about {status_gb} GB (their columns are {_pct(up['status_columns_share_of_full_depth'])} of a full-depth file), so about
{plan_gb} GB, against {g['book_events']} GB for full depth. Ceilings: 2 GB a session, 5 GB a day, 10 GB kept, 50 GB in total. The
download fits over several days; keeping it all does not fit under 10 GB with what is already stored. The owner would have to allow
deleting raw files after a verified extraction, or raise that ceiling.

**Time.** Measured: about {max(t11['seconds']):.0f} s of processing a pass for this pilot's {total_moved / 1e6:.0f} MB, and
{sum(r['seconds'] for r in moved):.0f} s to fetch them. Scaled to {plan_gb} GB this is roughly
{max(t11['seconds']) * plan_gb * 1000 / (total_moved / 1e6) / 60:.0f} minutes a processing pass and
{sum(r['seconds'] for r in moved) * plan_gb * 1000 / (total_moved / 1e6) / 60:.0f} minutes of transfer spread over several days
(estimates).

**Metadata** is the likely bottleneck: end date, token mapping and event identifier come from the REST route, whose daily allowance
is shared with both campaigns, and that route refused this pilot.

**Protocol to freeze before buying:** one instant a day at 14:00 UTC; the frozen CONTINUOUS-4 models, unchanged; a gap rule chosen in
advance; fills at the ask ten minutes later with the existing fee stresses; event-clustered inference; a single evaluation. Primary
question: **can a large net edge be ruled out on real quotes?** Not: is there a small one.

## 8. Direct Polymarket collection (no connection was made)

* **Terms** (effective 2026-08-11, read on 2026-12-06, not re-read now): section 4.2 bars robots and crawlers on any interface,
  including the API, and nothing grants a research exception. No written permission has been obtained.
* **France:** the ANJ ordered internet providers on 16 July 2026 to block the Polymarket site
  ([ANJ notice](https://anj.fr/promotion-dune-offre-de-jeux-dargent-illegale-blocage-du-site-polymarket)). The notice is about
  betting and promotion; it says nothing about reading data, and no research exemption appears on the pages read. It also states that
  publishing such a site's odds in order to promote it is punishable (100 000 EUR). The decision text itself was not read.
  Whether the API addresses are blocked was not tested.
* Polymarket's developer documentation is reported by a web search to list France as close-only for trading (not read directly).
* **Conclusion:** not cleared. Do not collect directly from France, and never use a VPN. The older allowlist entries and WebSocket
  authorisation in `CLAUDE.md` predate the block and should be treated as suspended unless the owner has written permission and has
  checked the French position. The draft inquiry in the repository describes the owner as being in the United States: correct it
  before sending anything. This is not legal advice.

## 9. Recommendation

**Do not buy the Files add-on now.** It would be a scientifically meaningful purchase for one narrow study: what trading really
costs, and whether any large edge survives that cost. It would not settle whether a small edge exists.

Reconsider when all of these hold: the add-on is actually on sale; Vike has answered the question in section 1; a metadata route is
confirmed; a study is registered as in section 7; and the owner has recorded an exception to zero spend. The add-on includes history
since 2026-07-25, so one month should be enough to fetch what the study needs, within the storage ceilings; whether files may be kept
after a subscription ends has not been checked.

## 10. Pipeline, resources and the two campaigns

The pipeline reads the file's index first, then only the row groups and columns holding the chosen markets, estimates the size
before every download, and processes one row group at a time. To repeat the analysis offline, from the local files:
`scripts/files_pilot.py analyze {d['dates']['A']}`, then `scripts/files_pilot.py report`.

After the downloads: {d['resources']['free_disk_bytes_after'] / 2**30:.0f} GiB of disk free (floor 40 GiB),
{d['resources']['cumulative_download_bytes_after'] / 1e9:.1f} GB downloaded in total (ceiling 50), {d['resources']['active_storage_bytes_after'] / 1e9:.1f} GB
of research data kept (ceiling 10).

All work is on the branch `continuous-5-files-pilot`, in new files only. No campaign file, binding, account or schedule was changed
by this work. Raw files stay in `data/` (not in git). Nothing was deleted, bought or ordered.

{_campaigns(d['campaigns'])}
""")
    return '\n'.join(out)


def write() -> dict:
    data = collect()
    text = markdown(data)
    blob = json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False)
    for content in (text, blob):
        if re.search(r'0x[0-9a-fA-F]{40,}|(?<![\d.])\d{30,}', content):
            raise ValueError('a market or token identifier is in the report: not written')
    REPORTS.mkdir(parents=True, exist_ok=True)
    (REPORTS / 'results.json').write_text(blob + '\n')
    (REPORTS / 'README.md').write_text(text)
    return data
