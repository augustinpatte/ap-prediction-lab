"""Every JSON deliverable and the results page, built from local files only (no request). Aggregates only: no identifier of a
market, token or event reaches a committed file."""
from __future__ import annotations

import collections
import gzip
import hashlib
import json
from datetime import datetime, timezone

import numpy as np
import polars as pl

from ..config import Config
from . import REPORTS, ROOT, STATE, books, economics, evaluation, models, planner, quotes
from .client import PHASE_CAPS, in_protected


def log() -> list:
    return [json.loads(x) for x in (STATE / 'requests.jsonl').read_text().splitlines() if x.strip()]


def cached(kind: str):
    for path in sorted((STATE / 'cache').glob(f'{kind}__*.json.gz')):
        with gzip.open(path, 'rt') as f:
            yield json.load(f)


def route(entry: dict) -> str:
    return entry['path'].replace('/v1/polymarket/', '').split('/0x')[0]


def metadata_records() -> dict:
    return {d['path'].rsplit('/', 1)[-1]: (d['body'][0] if d['body'] else None) for d in cached('markets') if 'query' not in d['params']}


def api_validation() -> dict:
    entries = log()
    meta = metadata_records()
    detail_keys = sorted({k for e in entries if e['path'].startswith('/v1/polymarket/markets/0x') for k in e.get('response_keys', [])})
    gamma = {}
    for name in ('priceset', 'priceset_a2'):
        m = pl.read_parquet(Config(ROOT).path('data', 'processed', name, 'markets.parquet'), columns=['cid', 'event_id'])
        gamma.update({c.lower(): str(e) for c, e in m.iter_rows()})
    shared = [(str(r['event_id']), gamma[c]) for c, r in meta.items() if r and r.get('event_id') and c in gamma]
    status, lag, rows_total, oldest, book_only, mirrored, mirror_n = collections.Counter(), [], 0, None, None, 0, 0
    sealed_rows = 0
    pages = {}
    for d in cached('events'):
        events, p = d['body']['events'], d['params']
        if p.get('event_type') == 'book':
            book_only = (book_only is None or book_only) and all(e['event_type'] == 'book' for e in events)
        if p.get('limit') == '100':
            pages['second' if 'cursor' in p else 'first'] = (p, events)
        rows_total += len(events)
        sealed_rows += sum(in_protected(e['ts']) or in_protected(e['local_ts']) for e in events)
        for i, e in enumerate(events):
            oldest = int(e['ts']) if oldest is None else min(oldest, int(e['ts']))
            if e['event_type'] == 'status':
                status[e['status']] += 1
            elif i % 200 == 0:
                lag.append(int(e['local_ts']) - int(e['ts']))
        if len(p['token_ids'].split(',')) == 2:
            a, b = p['token_ids'].split(',')
            last = {}
            for e in events:
                if e['event_type'] == 'price_change':
                    last[str(e['token_id'])] = (float(e['best_bid']), float(e['best_ask']), int(e['ts']))
                    if a in last and b in last and last[a][2] == last[b][2]:
                        mirror_n += 1
                        mirrored += abs(last[a][0] - (1 - last[b][1])) < 1e-9 and abs(last[a][1] - (1 - last[b][0])) < 1e-9
    paging = None
    if len(pages) == 2:
        p = {k: v for k, v in pages['first'][0].items() if k != 'limit'}
        for d in cached('events'):
            if d['params'].get('limit') == '50000' and {k: v for k, v in d['params'].items() if k != 'limit'} == p:
                joined = pages['first'][1] + pages['second'][1]
                paging = joined == d['body']['events'][:len(joined)]
    snapshots = [d['body'] for d in cached('orderbook')]
    quota = [e['quota'] for e in entries if e['quota'].get('x-vike-quota-remaining')]
    pilot = [e for e in entries if e['phase'] == 'pilot']
    return {
        'pilot': {'requests': len(pilot), 'cap': PHASE_CAPS['pilot'][0], 'megabytes': round(sum(e['bytes'] for e in pilot) / 1e6, 2),
                  'refusals': sum(e['status'] == 'refused' for e in pilot)},
        'market_detail_fields_returned': detail_keys,
        'resolution_source_field_present': 'resolution_source' in detail_keys,
        'token_order': token_order(),
        'parent_event_identity': {'markets_also_held_from_gamma': len(shared), 'event_id_equal': sum(a == b for a, b in shared)},
        'resolution_rules': {'records': sum(r is not None for r in meta.values()),
                             'with_description': sum(bool(r and r.get('description')) for r in meta.values())},
        'history_older_than_30_days': {'oldest_row_utc': datetime.fromtimestamp(oldest / 1000, timezone.utc).strftime('%Y-%m-%d'),
                                       'note': 'long history confirmed only for markets the recorder followed then'},
        'orderbook_at_ts': {'requests': len(snapshots), 'non_empty': sum(bool(s) for s in snapshots),
                            'max_levels_per_side': max((max(collections.Counter(r['side'] for r in s).values()) for s in snapshots if s), default=0),
                            'meaning': 'the last stored snapshot at or before ts (as_of_ts), not the book at ts'},
        'book_only_filter_returns_only_snapshots': book_only,
        'pagination_two_pages_equal_one_page': paging,
        'quota_headers': {'names': sorted({k for q in quota for k in q}), 'last_remaining': quota[-1]['x-vike-quota-remaining']},
        'timestamps': {'receipt_minus_venue_ms_median': float(np.median(lag)), 'receipt_minus_venue_ms_p99': float(np.quantile(lag, 0.99)),
                       'decision_clock': 'receipt time (local_ts)'},
        'recording_status_rows': dict(status),
        'second_outcome_book_is_mirror': {'matching': int(mirrored), 'compared': int(mirror_n)},
        'rows_read': rows_total,
        'sealed_period': {'client_rule': 'any window touching 2026-10-01..2026-11-15 is refused before sending',
                          'event_rows_dated_inside_it_in_cache': int(sealed_rows)},
    }


def token_order() -> dict:
    """Rows whose first listed token is also the first token of the settlement."""
    joined, _ = evaluation.with_outcomes()
    have = joined.filter(pl.col('y').is_not_null())
    return {'sample_rows_with_outcome': have.height, 'listing_first_token_equals_settlement_first_token':
            have.filter(pl.col('first_token') == pl.col('token_a')).height}


def metadata_validation() -> dict:
    meta = metadata_records()
    got = [r for r in meta.values() if r]
    fields = ('question', 'description', 'outcomes', 'category', 'tags', 'event_id', 'event_slug', 'event_title', 'end_date', 'token_ids')
    from .sample import city_metadata
    return {'records_requested': len(meta), 'empty_answers': len(meta) - len(got),
            'share_with_field': {f: round(sum(bool(r.get(f)) for r in got) / len(got), 4) for f in fields},
            'category_counts': dict(collections.Counter(r.get('category') or 'unknown' for r in got)),
            'source': dict(collections.Counter(r.get('source') or 'unknown' for r in got)),
            'outcome_labels_yes_no': sum(r.get('outcomes') == ['Yes', 'No'] for r in got),
            'temperature_cities_with_parsed_station_rules': len(city_metadata()),
            'not_point_in_time': 'records were read after the decision dates of the historical sample; rules text could have changed'}


def quota_planner() -> dict:
    entries = log()
    purpose = {'events': 'quotes', 'orderbook': 'quotes', 'markets': 'metadata', 'settlements': 'verification_and_settlement',
               'settlements/bulk': 'verification_and_settlement'}
    days: dict = {}
    for e in entries:
        d = days.setdefault(e['utc'][:10], collections.Counter())
        d[purpose.get(route(e), 'other')] += 1
        d['total'] += 1
    return {'daily_targets': planner.TARGETS | {'reserve': 25}, 'account_limit_per_utc_day': 400, 'rate_used_per_minute': 60,
            'actual_by_utc_day': {k: dict(v) for k, v in sorted(days.items())},
            'note_metadata': 'listing pages are counted as metadata. 213 requests of 7 December were already used by the earlier pilot.',
            'typical_replay_day_estimate': {
                'basis': 'ESTIMATE: 20 city listings + 20 culture listings + up to 60 metadata + quote windows for about 260 tokens + settlements',
                'allocation': planner.allocate(400, {'quotes': planner.quote_requests([260]), 'metadata': 100, 'verification_and_settlement': 60})}}


def acquisition_manifest() -> dict:
    entries = log()
    rows = collections.defaultdict(lambda: [0, 0])
    for e in entries:
        key = (e['phase'], e['utc'][:10], route(e))
        rows[key][0] += 1
        rows[key][1] += e['bytes']
    ledger = json.loads((ROOT / 'data/download_ledger.json').read_text())['entries']
    ids = {e['reservation_id']: e['label'] for e in ledger if e.get('reservation_id')}
    external = collections.defaultdict(int)
    count = collections.Counter()
    for e in ledger:
        label = e['label'] if e.get('reservation_id') else ids.get(e.get('finalizes'), '')
        for name, key in (('weather iem', 'iowa_environmental_mesonet'), ('weather open-meteo', 'open_meteo_previous_runs')):
            if label.startswith(name):
                external[key] += e['bytes']
                count[key] += bool(e.get('reservation_id'))
    windows = quotes.done()
    sealed = STATE / 'sealed_outcomes.jsonl'
    return {'vike': [{'phase': p, 'utc_day': d, 'route': r, 'requests': n, 'bytes': b} for (p, d, r), (n, b) in sorted(rows.items())],
            'vike_total': {'requests': len(entries), 'bytes': sum(e['bytes'] for e in entries),
                           'statuses': dict(collections.Counter(str(e['status']) for e in entries))},
            'external': {k: {'requests': count[k], 'bytes': external[k]} for k in external},
            'quote_windows': {'count': len(windows), 'complete': sum(w['complete'] for w in windows), 'token_windows': sum(len(w['tokens']) for w in windows),
                              'index_sha256': hashlib.sha256(quotes.INDEX.read_bytes()).hexdigest()},
            'outcomes': {'conditions': len({json.loads(x)['condition_id'] for x in sealed.read_text().splitlines()}),
                         'file_sha256': hashlib.sha256(sealed.read_bytes()).hexdigest()},
            'parquet_files': 0, 'spend_usd': 0, 'project_download_ledger_total_bytes': sum(e['bytes'] for e in ledger),
            'raw_data_location': 'data/vike_expanded/ (local, never committed)'}


def feature_availability() -> dict:
    table = pl.read_parquet(evaluation.TABLE)
    by = {}
    for study in ('weather', 'culture'):
        f = table.filter(pl.col('study') == study)
        by[study] = {c: round(float(f[c].is_finite().sum()) / f.height, 4) for c in books.ODD + books.EVEN} | {'rows': f.height}
    full = table.filter((pl.col('study') == 'weather') & pl.col('p:B0n').is_not_null()).group_by(['event_id', 't']).agg(pl.col('p').sum().alias('s'))
    gap = np.abs(full['s'].to_numpy() - 1)
    families = {
        'order_book_imbalance': ('imb_top, imb_5', 'predictive and execution'), 'microprice': ('micro', 'predictive and execution'),
        'spread_and_relative_spread': ('spread, rel_spread', 'execution mainly'), 'depth': ('log_depth5', 'execution mainly'),
        'liquidity_change': ('depth_chg over at most 10 minutes', 'predictive and execution'),
        'transaction_flow': ('flow_10m (first outcome token trades only)', 'predictive'),
        'trade_size_concentration': ('max_trade_share', 'predictive'),
        'complementary_outcome_discrepancy': ('none: the two books mirror each other, so the discrepancy is zero by construction', 'no information'),
        'volume_acceleration': ('not measured: needs more than the 10-minute window fetched', 'unmeasured'),
        'cross_market_relationships': ('exhaustive temperature ranges only: sum of midpoints', 'predictive (tested as B0n)')}
    return {'share_of_decision_rows': by,
            'families': {k: {'measure': v[0], 'role': v[1]} for k, v in families.items()},
            'exhaustive_weather_events_fully_quoted': int(full.height),
            'sum_of_midpoints_minus_one': {'median_abs': float(np.median(gap)), 'p90_abs': float(np.quantile(gap, 0.9))} if full.height else None,
            'history': 'before 2026-11-05 only about 2,140 markets were recorded; no temperature event of the sample predates 19 November',
            'training_status': 'BOOK-1 trained walk-forward; evaluation events below the registered 200: UNDERPOWERED'}


def lead_composition() -> dict:
    """Post-hoc description of the frozen EM1 weather positions."""
    table = pl.read_parquet(evaluation.TABLE)
    scored = table.filter(models.scored(table) & (pl.col('study') == 'weather'))
    fills = [s for s in economics.signals(scored, 'EM1') if s['status'] == 'fillable']
    proofs = {json.loads(x)['condition_id'] for x in (STATE / 'proofs.jsonl').read_text().splitlines() if '"verified"' in x}
    every = {s['cid'].lower() for m in ('W1', 'W2', 'C1', 'EM1', 'EM2-MF-0') for s in economics.signals(table.filter(models.scored(table)), m)
             if s['status'] == 'fillable'}
    return {'fillable': len(fills), 'share_buying_the_No_side': round(sum(s['side'] == 'B' for s in fills) / len(fills), 4),
            'median_price_paid': float(np.median([s['price'] for s in fills])),
            'median_recorded_size_shares': float(np.median([s['size'] for s in fills])),
            'frozen_model_conditions_verified_on_chain': f'{len(every & proofs)} of {len(every)}'}


def pct(x) -> str:
    return 'n/a' if x is None else f'{100 * x:+.1f}%'


def num(x, d=4) -> str:
    return 'n/a' if x is None else f'{x:+.{d}f}'


def score_row(name: str, v: dict) -> str:
    if not v.get('rows') or v['log_loss']['difference'] is None:
        return f'| {name} | {v.get("rows", 0)} | {v.get("events", 0)} | n/a | n/a | n/a | n/a |'
    m = v['log_loss']
    return (f'| {name} | {v["rows"]} | {v["events"]} | {m["model"]:.4f} vs {m["base"]:.4f} | {num(m["difference"])} ({num(m["lo"])} to '
            f'{num(m["hi"])}) | {num(m["date_blocks"]["lo"])} to {num(m["date_blocks"]["hi"])} | {num(v["brier"]["difference"], 5)} |')


SCORE_HEAD = ['| Model | Rows | Events | Log loss: model vs market | Difference (95%) | Same, resampling dates | Brier difference |',
              '|---|---:|---:|---|---|---|---:|']


MIN_EVENTS_FOR_SPREAD = 10      # below this, intervals and concentration figures are noise and are not printed


def money_rows(label: str, v: dict) -> list:
    out = []
    for arm in ('reference', 'TARGET50'):
        a = v[arm]
        if not a.get('positions'):
            out.append(f'| {label} | {arm} | {v["accepted_signals"]} | 0 | 0 | n/a | n/a | n/a | n/a | n/a | n/a |')
            continue
        lo, hi = a['return_per_dollar_95_by_date']
        if a['events'] < MIN_EVENTS_FOR_SPREAD:
            out.append(f'| {label} | {arm} | {v["accepted_signals"]} | {a["positions"]} | {a["settled"]} | ${a["base"]["net_usd"]:.0f} | '
                       f'{pct(a["base"]["return_per_dollar"])} (only {a["events"]} events) | too few | too few | too few | {a["peak_utilisation"]:.0%} |')
            continue
        out.append(f'| {label} | {arm} | {v["accepted_signals"]} | {a["positions"]} | {a["settled"]} | ${a["base"]["net_usd"]:.0f} | '
                   f'{pct(a["base"]["return_per_dollar"])} ({pct(lo)} to {pct(hi)}) | {pct(a["double_fees"]["return_per_dollar"])} / '
                   f'{pct(a["two_ticks_worse"]["return_per_dollar"])} | {pct(a["without_5_best_events"])} | '
                   f'{"n/a" if a["top_event_share_of_gains"] is None else f"{a["top_event_share_of_gains"]:.0%}"} | {a["peak_utilisation"]:.0%} |')
    return out


def results_page(r: dict, cov: dict, lead: dict, verification: dict) -> str:
    pred, prim, econ = r['predictive'], r['primary'], r['economics']
    diag, fixed = r['weather_diagnostics'], r['post_hoc_corrected_observations']
    w = r['periods']['weather']
    c = r['periods']['culture']
    region = next(g for g in pred['weather']['calibration']['market']['regions'] if g['from'] == 0.05)
    names = {'H_W1': 'Weather forecast alone beats the price', 'H_W2': 'Price corrected by the forecast beats the price',
             'H_C': 'Frozen culture recalibration beats the price', 'H_M': 'Order-book features beat the price'}
    lines = [
        '# VIKE-EXP-1: what was actually run and what came out', '',
        'Generated by `scripts/vike_research.py report` from result files. **Retrospective**: registered before outcomes were read,',
        'but the period was already over. Money figures are a paper simulation: no order existed. Quote data © Vike (vike.io). Weather',
        'data by [Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0) and the Iowa Environmental Mesonet.', '',
        '## Bottom line', '',
        f'* **No registered hypothesis was demonstrated.** None of the four.',
        f'* A weather model built only from forecasts is **clearly worse** than the market price.',
        '* Adding the forecast to the price changes nothing measurable.',
        '* Culture recalibration points the same way as before but the interval includes zero.',
        '* One unregistered pattern in weather deserves a registered test on new days. It is not evidence of profit.', '',
        '## The four registered tests', '',
        '| Test | Verdict | Events | Log-loss difference vs market (negative favours the model) | Holm p |', '|---|---|---:|---|---:|']
    for k, v in ((k, prim[k]) for k in names):
        if v['verdict'] == 'UNDERPOWERED':
            lines.append(f'| {names[k]} | UNDERPOWERED | {v["events"]} of {v["required"]} needed | not tested | n/a |')
        else:
            worse = v['difference'] > 0 and v['lo'] > 0
            lines.append(f'| {names[k]} | {"NO: worse than the market" if worse else v["verdict"].replace("_", " ")} | {v["events"]} | '
                         f'{num(v["difference"])} ({num(v["lo"])} to {num(v["hi"])}) | {v["holm_p"]:.2g} |')
    lines += [
        '', '## Sample actually used', '',
        '| | Weather | Culture |', '|---|---|---|',
        f'| Decision period | {w["first_decision"][:10]} to {w["last_decision"][:10]} | {c["first_decision"][:10]} to {c["last_decision"][:10]} |',
        f'| Events / markets / scored rows | {w["events"]} / {w["markets"]} / {w["rows"]} | {c["events"]} / {c["markets"]} / {c["rows"]} |',
        f'| Rows with a quote at most 60 s old | {cov["weather_coverage"]["quote_within_60s"]:.0%} | {cov["culture_coverage"]["quote_within_60s"]:.0%} |',
        f'| Rows with a rebuildable book | {cov["weather_coverage"]["verified_book_at_t"]:.0%} | {cov["culture_coverage"]["verified_book_at_t"]:.0%} |',
        f'| Rows with a quote 10 minutes later | {cov["weather_coverage"]["execution_quote"]:.0%} | {cov["culture_coverage"]["execution_quote"]:.0%} |',
        '', 'Scored markets are the ones the recorder followed and that were quoting. That is not a random sample of contracts.',
        f'Settlements: {verification["result"].get("verified", 0)} of {verification["requested"]} conditions checked were verified on chain '
        f'(every condition held by a frozen model: {lead["frozen_model_conditions_verified_on_chain"]}).',
        '', '## Weather', '', *SCORE_HEAD,
        score_row('W1 forecast only', pred['weather']['W1']), score_row('W2 price + forecast', pred['weather']['W2']),
        score_row('EM1 frozen', pred['weather']['EM1']), score_row('EM2-MF-0 frozen', pred['weather']['EM2-MF-0']),
        score_row('normalised price (B0n)', pred['weather']['B0n']), '',
        'Paired comparisons (difference of log loss): ' +
        f'W1 minus EM1 {num(pred["weather"]["W1_vs_EM1"]["log_loss"]["difference"])}, W1 minus EM2 {num(pred["weather"]["W1_vs_EM2"]["log_loss"]["difference"])}, '
        f'W2 minus EM2 {num(pred["weather"]["W2_vs_EM2"]["log_loss"]["difference"])}.', '',
        f'Calibration slope (1 is perfect): market {pred["weather"]["calibration"]["market"]["slope"]:.2f}, W1 {pred["weather"]["calibration"]["W1"]["slope"]:.2f}, '
        f'W2 {pred["weather"]["calibration"]["W2"]["slope"]:.2f}.', '',
        f'**Why W1 loses.** Its forecast error is {diag["bias_corrected_mae_c"]:.2f} °C on average, and it used forecasts issued 48 hours before each '
        'hour, while traders at the decision already had newer runs. The blend gave the forecast a slightly negative weight '
        f'({r["w2_walk_forward"]["instants"][-1]["g"]:+.2f}): whatever it knows is already in the price. This does not say that no weather model '
        'can help; it says this one, at this delay, does not.', '',
        '### A bug found after the first run', '',
        f'The station reader skipped the half-hourly reports of non-US airports, so the rebuilt maximum was one degree low and failed to match '
        f'the settled range in {diag["events_whose_winning_range_is_not_reproduced"]["not_reproduced"]} of '
        f'{diag["events_whose_winning_range_is_not_reproduced"]["events_checked"]} events. Fixed: '
        f'{fixed["diagnostics"]["events_whose_winning_range_is_not_reproduced"]["not_reproduced"]} mismatches. The registered numbers above are '
        f'left as run. Post-hoc with the fix: W1 {num(fixed["W1"]["log_loss"]["difference"])}, W2 {num(fixed["W2"]["log_loss"]["difference"])}. '
        'The conclusion is the same.', '',
        '## Culture (CULT-CAL-1)', '', *SCORE_HEAD,
        score_row('C1 frozen recalibration', pred['culture']['C1']), score_row('C1, one weight per event', pred['culture']['C1_equal_event_weight']),
        score_row('EM1 frozen', pred['culture']['EM1']), score_row('EM2-MF-0 frozen', pred['culture']['EM2-MF-0']), '',
        f'C1 minus EM2-MF-0: {num(pred["culture"]["C1_vs_EM2"]["log_loss"]["difference"])}. The narrow culture model is no better than the old general one.', '',
        'By horizon and subcategory (**descriptive only**, small groups, looked at after the fact):', '', *SCORE_HEAD,
        *[score_row(f'{k} horizon', v) for k, v in pred['culture']['by_horizon'].items()],
        *[score_row(k, v) for k, v in pred['culture']['by_subcategory'].items() if v.get('events', 0) >= 5], '',
        f'The sample reaches the registered minimum of 50 events exactly. {c["events"]} events cannot show a small effect.', '',
        '## Order-book features (BOOK-1)', '', *SCORE_HEAD,
        *[score_row(k, v) for k, v in pred['book'].items() if k != 'M1_vs_M0'], '',
        f'Features against the same model without them: {num(pred["book"]["M1_vs_M0"]["log_loss"]["difference"])} '
        f'({num(pred["book"]["M1_vs_M0"]["log_loss"]["lo"])} to {num(pred["book"]["M1_vs_M0"]["log_loss"]["hi"])}). '
        f'Only {prim["H_M"]["events"]} events could be evaluated after the training minimum, over {pred["book"]["M1"]["decision_dates"]} dates: '
        'these rows show nothing either way.', '',
        '## Money (paper simulation on recorded quotes)', '',
        'Separate $1,000 accounts. Buy only at or under the unchanged EM1 price ceiling, at the first quote 10 to 11 minutes later, at most the '
        'recorded size. Intervals resample decision dates.', '',
        '| Model | Account | Signals | Bought | Settled | Net | Return per dollar (95%) | Double fees / 2 ticks worse | Without 5 best events | Top event share of gains | Peak capital used |',
        '|---|---|---:|---:|---:|---:|---|---|---:|---:|---:|']
    for study, label in (('weather', 'Weather'), ('culture', 'Culture'), ('book', 'Order book')):
        for m, v in econ.get(study, {}).items():
            lines += money_rows(f'{label} {m}', v)
    a, b = econ['weather']['EM1']['TARGET50'], econ['weather']['EM1']['reference']
    lines += [
        '', 'Accounts of different models are never added together. Positions in a few culture or blend markets mean nothing.', '',
        '## The one thing worth testing next (unregistered, not evidence)', '',
        f'The old frozen EM1, a comparator here, made money on weather: {pct(a["base"]["return_per_dollar"])} per dollar in TARGET50 and '
        f'{pct(b["base"]["return_per_dollar"])} in the reference account, where the date interval is '
        f'{pct(b["return_per_dollar_95_by_date"][0])} to {pct(b["return_per_dollar_95_by_date"][1])}.', '',
        f'* What it does: {lead["share_buying_the_No_side"]:.0%} of its fills buy "No", at a median price of {lead["median_price_paid"]:.2f}.',
        f'* A matching pattern in the market: temperature ranges priced 5 to 15 cents (average {region["predicted"]:.1%}) happened '
        f'{region["observed"]:.1%} of the time ({region["rows"]} rows).',
        f'* Against it: EM1 does **not** predict better than the price (log loss {num(pred["weather"]["EM1"]["log_loss"]["difference"])}); it was one of '
        'many model and account combinations looked at; two weeks of one season; many cities share the same weather; median recorded size '
        f'{lead["median_recorded_size_shares"]:.0f} shares, so little money fits; fees are assumed.', '',
        'Treat it as a hypothesis to register on days nobody has seen, not as a result.', '',
        '## Limits', '',
        '* One late-November period. No second season, no independent period.',
        '* Training prices for old models were trade prices; here they are quote midpoints.',
        '* Market descriptions were read after the fact, not as they stood at each decision.',
        '* Cluster unit is the city-day or the event; cities and events can share causes.',
        '* Fees follow the assumed schedule of 27 November.',
        '* A settlement answer can list other markets. Only the sample conditions get their outcome written; the rest are discarded unread.', '',
        '## Not done', '',
        '* No economic (macro) data: see `macro_feasibility.md`.',
        '* No Parquet download.',
        '* The daily replay has been tested offline but has **not** run on live data yet.']
    return '\n'.join(lines) + '\n'


def build() -> dict:
    evaluation.dump('api_validation.json', api_validation())
    evaluation.dump('metadata_validation.json', metadata_validation())
    evaluation.dump('quota_planner.json', quota_planner())
    evaluation.dump('acquisition_manifest.json', acquisition_manifest())
    evaluation.dump('em2_feature_availability.json', feature_availability())
    results = json.loads((REPORTS / 'results.json').read_text())
    coverage = json.loads((REPORTS / 'historical_coverage.json').read_text())
    verification = json.loads((REPORTS / 'settlement_verification.json').read_text())
    lead = lead_composition()
    evaluation.dump('weather_lead_description.json', lead)
    (REPORTS / 'actual_research_results.md').write_text(results_page(results, coverage, lead, verification))
    return {'written': sorted(p.name for p in REPORTS.iterdir())}
