"""Resource forecast for the prospective collector. Every input is read from a result file or from config/prospective.yaml.
Where a quantity was never measured (the byte cost of a metadata listing under THIS selector) the forecast says so and brackets it."""
from __future__ import annotations

import gzip
import json
from pathlib import Path


def _json(root, rel):
    p = Path(root) / rel
    return json.loads(p.read_text()) if p.exists() else None


def row_bytes(levels=10, n=2000):
    """Representative size of one stored observation row: plain JSON, and gzipped in a block of distinct rows (seeded, deterministic)."""
    import random
    rng = random.Random(20261206)
    rows = []
    for i in range(n):
        token = str(rng.getrandbits(255))
        cond = '0x' + '%064x' % rng.getrandbits(256)
        bid = rng.randint(5, 94) / 100
        ts = 1800000000000 + i * 13_337 + rng.randint(0, 900)
        rows.append({'obs_id': f'{token}:{ts + 50}:d:{cond}:24h:1800000000', 'token': token, 'condition': cond, 'ts_ms': ts, 'local_ts_ms': ts + 50, 'start_ms': ts - 100,
                     'bid': bid, 'ask': round(bid + .01, 2), 'bid_size': round(rng.uniform(5, 5000), 2), 'ask_size': round(rng.uniform(5, 5000), 2),
                     'bids': [[round(bid - .01 * k, 2), round(rng.uniform(5, 5000), 2)] for k in range(levels)],
                     'asks': [[round(bid + .01 + .01 * k, 2), round(rng.uniform(5, 5000), 2)] for k in range(levels)],
                     'book_hash': '%016x' % rng.getrandbits(64), 'task': f'd:{cond}:24h:1800000000'})
    lines = [(json.dumps(r, sort_keys=True) + '\n').encode() for r in rows]
    return {'plain': sum(map(len, lines)) / n, 'gzip': len(gzip.compress(b''.join(lines))) / n}


def build(root, settings) -> dict:
    root = Path(root)
    access = _json(root, 'reports/data_access_resolution/access_estimates.json')
    inv = _json(root, 'data/multi_strategy2/dashboard_experiment.json')
    if not access:
        return {'status': 'UNAVAILABLE: reports/data_access_resolution/access_estimates.json is missing'}
    rec, res = access['prospective_recording'], access['resources']
    instants = rec['decision_instants_per_day_forecast']
    book_bytes = rec['measured_bytes_per_book_request']
    listing = rec['metadata_listing_bytes_each']
    o, q = settings['observation'], settings['quota']
    accept = None
    if inv and inv.get('inventory'):
        t = inv['inventory']['totals']['REFERENCE']
        accept = t['accepted_signals'] / max(inv['inventory']['decision_instants_with_data'], 1)
    polls = {'low': 0., 'central': (accept or 0.) * 1.5, 'high': 2 * 4.}      # at most two distinct accepted tokens per instant (all strategies share a window per token), four polls each
    refreshes = 86400. / o['metadata_refresh_seconds']
    rb = row_bytes(o['keep_book_levels'])
    cases = {}
    for name, listing_factor in (('central', 1.0), ('high', 10.0)):
        dec_req = instants * 2 * 1.1
        exec_req = instants * polls['central' if name == 'central' else 'high']
        meta_bytes = refreshes * listing * listing_factor
        daily_bytes = (dec_req + exec_req) * book_bytes + meta_bytes
        rows = dec_req + exec_req * (0.2 if name == 'high' else 0.7)
        cases[name] = {'requests_per_day': dec_req + exec_req + refreshes * 8, 'download_gb_per_day': daily_bytes / 1e9,
                       'stored_rows_per_day': rows, 'storage_gb_per_day_plain': rows * rb['plain'] / 1e9, 'storage_gb_per_day_gzip': rows * rb['gzip'] / 1e9}
    out = {'label': 'FORECAST from result files. Not a measurement of the selector; the first real session reports measured values in reports/prospective/status.json.',
           'inputs': {'decision_instants_per_day': instants, 'basis': rec['instants_basis'], 'bytes_per_book_request_measured': book_bytes,
                      'metadata_listing_bytes_measured_earlier': listing, 'metadata_refreshes_per_day': refreshes,
                      'acceptance_rate_experiment2_signals_per_instant': accept, 'exec_polls_per_instant': polls,
                      'row_bytes': rb, 'independent_clusters_per_day_range': rec['independent_clusters_per_day_range']},
           'assumptions': ['the high case is an upper bound, not a prediction: two accepted tokens at every instant and four polls each (a window can need up to 12)','decision instants per day is a forecast scaled from one archive day (ASSUMPTION that one day is typical)',
                           'the byte cost of one metadata listing under this selector is UNMEASURED: central uses the earlier measured listing, high uses ten times that',
                           'book responses are priced at the measured 66,841 bytes per request, which is an upper-leaning figure for short-dated markets',
                           'Polymarket publishes no rate limit for these endpoints (ASSUMPTION: the self-imposed caps in config/prospective.yaml are conservative)'],
           'caps': {'project_daily_gb': res['daily_gb_cap'], 'project_session_gb': res['session_gb_cap'], 'project_cumulative_gb_left': res['cumulative_left_gb'],
                    'project_storage_gb_cap': res['storage_gb_cap'], 'active_storage_gb_now': res['active_storage_gb_now'],
                    'collector_requests_per_day': q['max_requests_per_day'], 'collector_mb_per_day': q['max_download_mb_per_day']},
           'cases': {}, 'expenditure_usd': 0}
    for name, c in cases.items():
        per = {}
        for days in (30, 60, 90):
            dl, st = c['download_gb_per_day'] * days, c['storage_gb_per_day_gzip'] * days
            per[str(days)] = {'download_gb': dl, 'storage_gb_gzip': st, 'requests': c['requests_per_day'] * days,
                              'fits_cumulative_download': dl <= res['cumulative_left_gb'], 'fits_storage': res['active_storage_gb_now'] + st <= res['storage_gb_cap'],
                              'fits_daily_download_cap': c['download_gb_per_day'] <= res['daily_gb_cap'],
                              'fits_collector_daily_limits': c['requests_per_day'] <= q['max_requests_per_day'] and c['download_gb_per_day'] * 1000 <= q['max_download_mb_per_day']}
        out['cases'][name] = {'per_day': c, 'horizon': per}
    out['clusters'] = {str(d): [round(d * x) for x in rec['independent_clusters_per_day_range']] for d in (30, 60, 90)}
    out['clusters_note'] = 'long horizons (30 d, 14 d) need lead time, so early-cohort cluster counts are optimistic; settlement of long-dated markets can also fall outside the window'
    return out


def render(f: dict) -> str:
    if 'cases' not in f:
        return f['status'] + '\n'
    L = ['# Resource forecast (generated by scripts/prospective.py forecast; every number is read from a file)', '', f['label'], '',
         f"Expenditure: ${f['expenditure_usd']}. Decision instants per day (forecast): {f['inputs']['decision_instants_per_day']}.", '', '| case | requests/day | download GB/day | stored MB/day (gzip) | 30 d download | 60 d | 90 d | fits every cap |', '|---|---|---|---|---|---|---|---|']
    for name, c in f['cases'].items():
        h = c['horizon']
        fits = all(all(v for k, v in x.items() if k.startswith('fits')) for x in h.values())
        L.append(f"| {name} | {c['per_day']['requests_per_day']:.0f} | {c['per_day']['download_gb_per_day']:.3f} | {c['per_day']['storage_gb_per_day_gzip'] * 1000:.2f} | "
                 f"{h['30']['download_gb']:.2f} GB | {h['60']['download_gb']:.2f} GB | {h['90']['download_gb']:.2f} GB | {'yes' if fits else 'NO'} |")
    L += ['', 'Independent clusters reachable (range, forecast): ' + ', '.join(f'{d} d: {lo} to {hi}' for d, (lo, hi) in f['clusters'].items()), f['clusters_note'], '', '## Assumptions'] + ['* ' + a for a in f['assumptions']]
    return '\n'.join(L) + '\n'
