"""Request, download and storage arithmetic for 500 to 10,000 markets, from rates MEASURED on the campaign's cached Vike pages and
limits quoted from provider pages. Reads the cache only; writes aggregates only. No request.

    python scripts/continuous_sizing.py --campaign ../ap-prediction-lab
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import statistics
import zlib
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / 'reports/continuous_1'
MARKETS = (500, 2000, 5000, 10000)
DAYS, MINUTES = 30, 30 * 1440
PAGE_ROWS, TOKENS_PER_REQUEST = 50_000, 100
# Quoted from the provider pages on 2026-12-22 (reports/continuous_1/provider_comparison.md).
STARTER_REQUESTS, PMXT_CREDITS, PMXT_PER_MESSAGE = 50_000, 250_000, 0.1
USABLE_REQUESTS = 45_000            # 10% kept for discovery, execution confirmations, settlement hints and errors
TOKEN_SIDES = 2                     # both outcome books, as VIKE-REPLAY-1 reads them
STORED_BYTES_PER_QUOTE = 200        # ASSUMPTION: one compact state per market per sweep


def measure(campaign: Path) -> dict:
    rows = raw = packed = 0
    rates, fresh = [], []
    windows: dict = collections.defaultdict(list)                # a window is all its pages: the busiest ones are paginated
    for path in sorted((campaign / 'data/vike_expanded/cache').glob('events__*.json.gz')):
        with gzip.open(path, 'rt') as f:
            page = json.load(f)
        params = page['params']
        if 'from_ms' not in params:
            continue
        key = (params['token_ids'], int(params['from_ms']), int(params['to_ms']))
        events = page['body']['events']
        blob = json.dumps(events, separators=(',', ':')).encode()
        rows, raw, packed = rows + len(events), raw + len(blob), packed + len(zlib.compress(blob, 6))
        windows[key] += [(str(e['token_id']), int(e['local_ts'])) for e in events]
    for (ids, start, end), events in sorted(windows.items()):
        n, minutes = len(ids.split(',')), (end - start) / 60_000
        count = collections.Counter(token for token, _ in events)
        rates += [v / minutes for v in count.values()] + [0.0] * max(0, n - len(count))
        at = start + 600_000                                      # the replay's decision instant inside its window
        fresh.append((len({token for token, ts in events if at - 60_000 <= ts <= at}), n))
    rates.sort()
    q = lambda f: rates[min(len(rates) - 1, int(f * len(rates)))]
    return {'windows': len(windows), 'token_windows': len(rates), 'rows': rows,
            'rows_per_token_minute': {'mean': statistics.mean(rates), 'median': q(.5), 'p90': q(.9), 'p99': q(.99)},
            'share_of_token_windows_silent': sum(r == 0 for r in rates) / len(rates),
            'share_of_tokens_with_a_row_in_60s': sum(a for a, _ in fresh) / sum(n for _, n in fresh),
            'bytes_per_row_decoded': raw / rows, 'bytes_per_row_compressed': packed / rows,
            'sample': 'cached weather and culture windows around 14:00 UTC; not representative of crypto or high-volume politics'}


def design_table(m: dict) -> dict:
    rate, size, packed = m['rows_per_token_minute']['mean'], m['bytes_per_row_decoded'], m['bytes_per_row_compressed']
    out = {}
    for n in MARKETS:
        tokens = n * TOKEN_SIDES
        month_rows = tokens * rate * MINUTES
        per_sweep = math.ceil(tokens / TOKENS_PER_REQUEST)
        stream = {'rows_per_month': month_rows, 'decoded_gb': month_rows * size / 1e9, 'compressed_gb': month_rows * packed / 1e9,
                  'mean_rows_per_second': tokens * rate / 60}
        full_tape = {'requests_per_month': max(math.ceil(month_rows / PAGE_ROWS), per_sweep * DAYS), 'decoded_gb': month_rows * size / 1e9}
        full_tape['fits_starter'] = full_tape['requests_per_month'] <= USABLE_REQUESTS
        interval = math.ceil(per_sweep * MINUTES / USABLE_REQUESTS)
        sweeps = MINUTES // interval
        sampled = {}
        for window_s in (60, 120):
            gb = tokens * rate * (window_s / 60) * sweeps * size / 1e9
            sampled[f'window_{window_s}s'] = {'decoded_gb': gb, 'compressed_gb': gb * packed / size}
        sampled |= {'sweep_every_minutes': interval, 'sweeps_per_day': sweeps / DAYS, 'requests_per_month': sweeps * per_sweep,
                    'requests_per_day': sweeps * per_sweep / DAYS, 'stored_state_gb': n * sweeps * STORED_BYTES_PER_QUOTE / 1e9}
        # hybrid: stream triggers (no request cost) -> one event window per batch every 2 minutes; the rest of the allowance sweeps all
        triggered = min(MINUTES // 2, USABLE_REQUESTS // 2)
        left = USABLE_REQUESTS - triggered
        hybrid = {'triggered_requests_per_month': triggered, 'background_sweep_every_minutes': math.ceil(per_sweep * MINUTES / left)}
        messages = tokens * rate * MINUTES
        pmxt = {'messages_per_month_if_one_per_book_row': messages, 'credits_needed': messages * PMXT_PER_MESSAGE,
                'share_of_month_covered_by_250k_credits': PMXT_CREDITS / (messages * PMXT_PER_MESSAGE),
                'minutes_until_credits_spent': PMXT_CREDITS / PMXT_PER_MESSAGE / (tokens * rate)}
        out[str(n)] = {'tokens': tokens, 'requests_per_full_sweep': per_sweep, 'categorisation_requests_once': n,
                       'continuous_stream': stream, 'polling_every_row': full_tape, 'polling_sampled': sampled, 'hybrid': hybrid,
                       'pmxt_starter_stream': pmxt}
    return out


def markdown(d: dict) -> str:
    m, t = d['measured'], dict(sorted(d['designs'].items(), key=lambda kv: int(kv[0])))
    full = d['limits']['usable_after_reserve'] * TOKENS_PER_REQUEST * m['rows_per_token_minute']['mean'] * m['bytes_per_row_decoded'] / 1e9
    r = m['rows_per_token_minute']
    lines = ['# Usage and storage for 500 to 10,000 markets', '', 'Generated by `scripts/continuous_sizing.py` from `sizing.json`.', '',
             f"Measured on {m['rows']:,} recorded rows ({m['token_windows']:,} token-windows): mean {r['mean']:.1f} rows per token per "
             f"minute (median {r['median']:.1f}, 90th percentile {r['p90']:.1f}), {m['bytes_per_row_decoded']:.0f} bytes a row decoded, "
             f"{m['bytes_per_row_compressed']:.0f} compressed. {m['share_of_token_windows_silent']:.0%} of token-windows were silent; "
             f"{m['share_of_tokens_with_a_row_in_60s']:.0%} of tokens had a row in the 60 s before a decision.", '',
             f"Sample: {m['sample']}. Two outcome books per market. A month is {DAYS} days.", '',
             '## Design 1: continuous stream of every book change (not sold near USD 30 for this universe)', '',
             '| Markets | Rows/s | Rows/month | Decoded GB/month | Compressed GB/month |', '|---:|---:|---:|---:|---:|']
    for n, x in t.items():
        s = x['continuous_stream']
        lines.append(f"| {int(n):,} | {s['mean_rows_per_second']:,.0f} | {s['rows_per_month'] / 1e9:,.2f} billion "
                     f"| {s['decoded_gb']:,.0f} | {s['compressed_gb']:,.0f} |")
    lines += ['', '## Design 2: poll every row of the event tape (Vike Starter, 50,000 requests)', '',
              '| Markets | Requests/month | Decoded GB/month | Fits? |', '|---:|---:|---:|---|']
    for n, x in t.items():
        s = x['polling_every_row']
        verdict = 'requests only: download far over the cap' if s['fits_starter'] else 'no'
        lines.append(f"| {int(n):,} | {s['requests_per_month']:,} | {s['decoded_gb']:,.0f} | {verdict} |")
    lines += ['', '## Design 3: sampled polling (a short window per sweep)', '',
              '| Markets | Sweep every | Requests/day | GB/month, 60 s window | GB/month, 120 s window |', '|---:|---:|---:|---:|---:|']
    for n, x in t.items():
        s = x['polling_sampled']
        lines.append(f"| {int(n):,} | {s['sweep_every_minutes']} min | {s['requests_per_day']:,.0f} "
                     f"| {s['window_60s']['decoded_gb']:.1f} | {s['window_120s']['decoded_gb']:.1f} |")
    lines += ['', f"**Download binds before requests.** Using all {d['limits']['usable_after_reserve']:,} requests with 100 tokens and a "
              f"60 s window moves about {full:.0f} GB a month. The project allows 50 GB in total (about 6 GB used) and the scanner is "
              'configured for 1 GB a day, so roughly three quarters of the request allowance is usable at 60 s, and less at 120 s.']
    lines += ['', '## Design 4: hybrid (stream triggers, then a window for the markets that moved, plus a background sweep)', '',
              '| Markets | Triggered batches | Background sweep every |', '|---:|---|---:|']
    for n, x in t.items():
        s = x['hybrid']
        lines.append(f"| {int(n):,} | every 2 min ({s['triggered_requests_per_month']:,} requests) "
                     f"| {s['background_sweep_every_minutes']} min |")
    lines += ['', '## pmxt Starter stream (250,000 credits, 0.1 credit per message)', '',
              'ASSUMPTION: one message per recorded book row. The provider does not define a message.', '',
              '| Markets | Credits needed/month | Time until the month\'s credits are spent |', '|---:|---:|---:|']
    for n, x in t.items():
        s = x['pmxt_starter_stream']
        lines.append(f"| {int(n):,} | {s['credits_needed']:,.0f} | {s['minutes_until_credits_spent']:,.0f} minutes |")
    lines += ['', 'One category request per market is needed on top (list rows carry no category): the "categorisation" cost equals '
              'the number of markets, once, plus new markets daily.', '', 'Contains aggregates derived from data (c) Vike (vike.io).']
    return '\n'.join(lines) + '\n'


def main() -> None:
    args = argparse.ArgumentParser()
    args.add_argument('--campaign', type=Path, default=ROOT.parent / 'ap-prediction-lab')
    a = args.parse_args()
    measured = measure(a.campaign)
    out = {'generated_utc': datetime.now(timezone.utc).isoformat(timespec='seconds'), 'measured': measured,
           'limits': {'vike_starter_requests_per_month': STARTER_REQUESTS, 'usable_after_reserve': USABLE_REQUESTS,
                      'pmxt_starter_credits': PMXT_CREDITS, 'pmxt_credits_per_message': PMXT_PER_MESSAGE},
           'designs': design_table(measured), 'attribution': '(c) Vike (vike.io); aggregates only'}
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / 'sizing.json').write_text(json.dumps(out, indent=1, sort_keys=True) + '\n')
    (OUT / 'sizing.md').write_text(markdown(json.loads((OUT / 'sizing.json').read_text())))
    print((OUT / 'sizing.md').read_text())


if __name__ == '__main__':
    main()
