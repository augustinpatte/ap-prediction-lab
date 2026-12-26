"""Everything after download, offline: extract the pilot markets, replay them, judge the registered criteria.

No outcome, settlement or winner is read anywhere. Every number about spreads, depth or acquisition cost is EXPLORATORY.
The output holds counts, shares and quantiles only: no market, token or condition identifier and no provider row.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import polars as pl
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

from ..em1_paper.engine import RATES
from . import MAIN, STATE, acquire, remote, targets
from .book import ONE, two_sided, walk
from .replay import L1Replay, TokenReplay

GRID_S = 600
NOTIONALS = (10.0, 100.0, 1000.0)
FILL_WINDOWS_MS = {'60s': 60_000, '600s': 600_000}
CASTS = {'event_type': pa.string(), 'side': pa.string(), 'status': pa.string(), 'price': pa.float64(), 'size': pa.float64(),
         'best_bid': pa.float64(), 'best_ask': pa.float64(), 'bid': pa.float64(), 'ask': pa.float64(),
         'bid_size': pa.float64(), 'ask_size': pa.float64()}
BOOK_ORDER = ['ts', 'local_ts', 'seq', 'event_type', 'side', 'price', 'size', 'best_bid', 'best_ask', 'bids', 'asks', 'status',
              'is_synthetic']


def day_ms(date: str) -> tuple[int, int]:
    a = int(datetime.fromisoformat(date).replace(tzinfo=timezone.utc).timestamp()) * 1000
    return a, a + 86_400_000


def markets_of(date: str, category: str) -> list[dict]:
    record = json.loads((acquire.folder(date, 'book_events', category) / 'record.json').read_text())
    taken = set(record['markets_taken'])
    return [m for m in targets.load(date, category) if m['condition_id'] in taken]


def _write(batches, path: Path, tokens: list[str]) -> dict:
    """Filter row groups one at a time (bounded memory) to the wanted tokens, in file order."""
    wanted = pa.array(tokens, pa.string())
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp, writer, rows, found = path.with_suffix('.tmp'), None, 0, set()
    for table in batches:
        for i, name in enumerate(table.column_names):
            if name in CASTS or name == 'token_id':
                table = table.set_column(i, name, table.column(name).cast(CASTS.get(name, pa.string())))
        table = table.filter(pc.is_in(table.column('token_id'), value_set=wanted))
        if writer is None:
            writer = pq.ParquetWriter(tmp, table.schema, compression='zstd')
        if table.num_rows:
            writer.write_table(table, row_group_size=200_000)
            rows += table.num_rows
            found |= set(pc.unique(table.column('token_id')).to_pylist())
    writer.close()
    tmp.replace(path)
    return {'rows': rows, 'tokens_wanted': len(tokens), 'tokens_found': len(found)}


def extract(date: str, stream: str, category: str) -> tuple[Path, dict]:
    tokens = [t for m in markets_of(date, category) for t in m['tokens']]
    path = STATE / 'extract' / f'{date}__{category}__{stream}.parquet'
    record_path = acquire.folder(date, stream, category) / 'record.json'
    if record_path.exists():
        record = json.loads(record_path.read_text())
        store = remote.ChunkStore(record_path.parent / 'chunks', record['file_bytes'])
        pf = remote.parquet(store)
        batches = (pf.read_row_group(g, columns=record['columns']) for g in record['row_groups_read'])
        stats = _write(batches, path, tokens) | {'footer_rows_equal_manifest': record['file_rows'] == record['manifest_rows']}
    else:                                                               # date A's best bid and ask files, already on disk
        source = MAIN / 'data/archive/vike2' / f'{stream}__{date}__{category}.parquet'
        known = {r['category']: r for r in json.loads((MAIN / 'data/archive/vike2/records.json').read_text()) if r['date'] == date}
        if acquire._sha(source) != known[category]['sha256']:
            raise acquire.Stop(f'{source.name} differs from the digest recorded when it was downloaded')
        pf = pq.ParquetFile(source)
        columns = acquire.COLUMNS[stream]
        batches = (pf.read_row_group(g, columns=columns) for g in range(pf.metadata.num_row_groups))
        stats = _write(batches, path, tokens) | {'footer_rows_equal_manifest': pf.metadata.num_rows == known[category]['rows']}
    return path, stats


def replay_file(path: Path, columns: list[str], make) -> dict:
    """token -> replay object, streaming. A token seen again after another one would mean the file is not token-sorted."""
    out: dict = {}
    current, obj = None, None
    for batch in pq.ParquetFile(path).iter_batches(batch_size=65_536, columns=['token_id'] + columns):
        cols = [batch.column(c).to_pylist() for c in ['token_id'] + columns]
        for row in zip(*cols):
            if row[0] != current:
                if obj is not None:
                    obj.finish()
                current = row[0]
                if current in out:
                    raise ValueError('the rows of a token are not contiguous')
                obj = out[current] = make()
            obj.feed(*row[1:])
    if obj is not None:
        obj.finish()
    return out


def _q(values, probs=(0.5, 0.9), digits=4) -> dict | None:
    if not len(values):
        return None
    a = np.asarray(values, dtype=float)
    return {'n': int(a.size), **{f'p{int(p * 100)}': round(float(np.quantile(a, p)), digits) for p in probs}}


def _share(num: int, den: int) -> float | None:
    return round(num / den, 6) if den else None


def one_category(date: str, category: str) -> dict:
    day = day_ms(date)
    grid = [day[0] + GRID_S * 1000 * k for k in range(1, 86_400 // GRID_S)]
    decision = grid.index(targets.instant(date) * 1000)
    markets = markets_of(date, category)
    counts: Counter = Counter()
    book_path, book_stats = extract(date, 'book_events', category)
    l2 = replay_file(book_path, BOOK_ORDER, lambda: TokenReplay(grid, day, counts))
    l1_path, l1_stats = extract(date, 'l1_quotes', category)
    l1 = replay_file(l1_path, ['local_ts', 'bid', 'ask', 'bid_size', 'ask_size'], lambda: L1Replay(grid))
    trade_path, trade_stats = extract(date, 'trades', category)
    trades = {k[0]: (g['local_ts'].to_numpy(), g['price'].to_numpy()) for k, g in
              pl.read_parquet(trade_path, columns=['token_id', 'local_ts', 'price']).sort('token_id', 'local_ts')
              .group_by('token_id', maintain_order=True)}

    agree: Counter = Counter()
    spreads, sizes, ages, mismatch = [], [], [], []
    exe: dict = {scope: Counter() for scope in ('decision', 'grid')}
    slip: dict = {(scope, n): [] for scope in ('decision', 'grid') for n in NOTIONALS}
    for market in markets:
        a, b = (l2.get(t) for t in market['tokens'])
        for token, side in zip(market['tokens'], (a, b)):
            if side is None:
                continue
            other = l1.get(token)
            for i, state in enumerate(side.states):
                if state is None:
                    agree['grid_unknown'] += 1
                    continue
                agree['grid_known'] += 1
                top, last = state
                if last is not None:
                    ages.append((grid[i] - last) / 1000)
                if not two_sided(top):
                    continue
                spreads.append((top[1] - top[0]) / ONE)
                sizes.append(top[3])
                quote = other.states[i] if other is not None else None
                if quote is not None and two_sided(quote[0]):
                    agree['l1_compared'] += 1
                    same = quote[0][:2] == top[:2]
                    agree['l1_price_equal'] += same
                    agree['l1_size_within10'] += same and all(abs(x - y) <= 0.1 * y for x, y in zip(top[2:], quote[0][2:]))
                    agree['l1_size_exact'] += same and all(abs(x - y) <= 1e-6 for x, y in zip(top[2:], quote[0][2:]))
                t = trades.get(token)
                if t is not None:
                    j = int(np.searchsorted(t[0], grid[i], side='right')) - 1
                    if j >= 0 and grid[i] - t[0][j] <= GRID_S * 1000:
                        mismatch.append(abs((top[0] + top[1]) / (2 * ONE) - float(t[1][j])))
        if a is not None and b is not None:
            for i in range(len(grid)):
                sa, sb = a.states[i], b.states[i]
                if sa is None or sb is None or not (two_sided(sa[0]) and two_sided(sb[0])):
                    continue
                agree['mirror_compared'] += 1
                gap = abs(sb[0][1] - (ONE - sa[0][0]))
                agree['mirror_within_tick'] += gap <= (100 if sa[0][0] % 100 == 0 and sb[0][1] % 100 == 0 else 10)
                agree['mirror_exact'] += gap == 0
        for side in (a, b):                                                       # buying either outcome at its own asks
            if side is None:
                continue
            for i, state in enumerate(side.states):
                if state is None or not two_sided(state[0]):
                    continue
                mid = (state[0][0] + state[0][1]) / (2 * ONE)
                fill = side.fills[i]
                for scope in ('grid',) + (('decision',) if i == decision else ()):
                    exe[scope]['two_sided_decisions'] += 1
                    for name, window in FILL_WINDOWS_MS.items():
                        ok = fill is not None and fill[0] - (grid[i] + 600_000) <= window and bool(fill[2])
                        exe[scope][f'fill_within_{name}'] += ok
                    if fill is not None and fill[0] - (grid[i] + 600_000) <= FILL_WINDOWS_MS['60s'] and fill[2]:
                        for n in NOTIONALS:
                            got = walk(fill[2], n)
                            if got is not None:
                                exe[scope][f'depth_fills_{int(n)}'] += 1
                                slip[(scope, n)].append(got[1] - mid)
                            exe[scope][f'depth_tried_{int(n)}'] += 1

    # T9: the Files rows against the quotes another route (REST) gave an earlier study at the same instant
    rest = targets.rest_quotes(date)
    cross: Counter = Counter()
    for market in markets:
        if market['condition_id'] not in rest:
            continue
        cross['rest_quoted'] += 1
        side = l2.get(market['tokens'][0])
        quote = side.stated[decision] if side is not None else None
        if quote is None or grid[decision] - quote[2] > 60_000:
            continue
        bid, ask = rest[market['condition_id']]
        cross['compared'] += 1
        cross['equal'] += abs(quote[0] / ONE - bid) < 1e-9 and abs(quote[1] / ONE - ask) < 1e-9

    exploratory_cost = {f'{scope}_{int(n)}_usd_price_above_mid': _q(v, digits=5) for (scope, n), v in slip.items()}
    minutes = set().union(*(r.minutes for r in l2.values())) if l2 else set()
    return {
        'category': category, 'markets': len(markets), 'extract': {'book_events': book_stats, 'l1_quotes': l1_stats,
                                                                   'trades': trade_stats},
        'counts': dict(sorted(counts.items())), 'agree': dict(sorted(agree.items())), 'cross_source': dict(cross),
        'minutes_with_any_row': len(minutes), 'fee_rate_assumed': RATES[category],
        'exploratory': {
            'label': 'EXPLORATORY: technical dates, no parameter is tuned and no profit is claimed',
            'spread': _q(spreads), 'top_ask_shares': _q(sizes, (0.1, 0.5, 0.9), 1),
            'age_of_last_update_s': _q(ages, (0.5, 0.9, 0.99), 1), 'abs_mid_minus_last_trade': _q(mismatch),
            'execution': {k: dict(sorted(v.items())) for k, v in exe.items()}, 'cost': exploratory_cost},
    }


def post_hoc(date: str, category: str) -> Counter:
    """ADDED AFTER THE REGISTERED RESULTS OF DATE A WERE SEEN, so it decides nothing. Two questions the low share of known books
    raised: what does a gap marker really cost (keep the book through it, judge it by the next venue snapshot), and how often is
    a top price available under the earlier studies' rule (the recorder's stated best, void after a gap, aged)."""
    day = day_ms(date)
    grid = [day[0] + GRID_S * 1000 * k for k in range(1, 86_400 // GRID_S)]
    counts: Counter = Counter()
    path = STATE / 'extract' / f'{date}__{category}__book_events.parquet'
    tokens = replay_file(path, BOOK_ORDER, lambda: TokenReplay(grid, day, counts, keep_through_gaps=True))
    for r in tokens.values():
        for i, state in enumerate(r.states):
            counts['token_grid_points'] += 1
            counts['kept_known'] += state is not None
            counts['kept_two_sided'] += state is not None and two_sided(state[0])
            quote = r.stated[i]
            if quote is not None and 0 < quote[0] < quote[1] < ONE:
                counts['stated_quote_any_age'] += 1
                counts['stated_quote_60s'] += grid[i] - quote[2] <= 60_000
                counts['stated_quote_600s'] += grid[i] - quote[2] <= 600_000
    return counts


def post_hoc_summary(counts: Counter) -> dict:
    n = counts['token_grid_points']
    return {
        'label': 'POST HOC, not registered: decides no verdict',
        'book_kept_through_gaps': {
            'token_grid_points_known': _share(counts['kept_known'], n), 'two_sided': _share(counts['kept_two_sided'], n),
            'all_venue_snapshots': {'compared': counts['snap_compared'],
                                    'price_equal': _share(counts['snap_price_equal'], counts['snap_compared']),
                                    'size_within_10pct': _share(counts['snap_size_within10'], counts['snap_compared']),
                                    'size_exact': _share(counts['snap_size_exact'], counts['snap_compared'])},
            'snapshots_that_follow_a_gap': {
                'compared': counts['snap_compared_after_gap'],
                'price_equal': _share(counts['snap_price_equal_after_gap'], counts['snap_compared_after_gap']),
                'size_within_10pct': _share(counts['snap_size_within10_after_gap'], counts['snap_compared_after_gap']),
                'size_exact': _share(counts['snap_size_exact_after_gap'], counts['snap_compared_after_gap'])}},
        'stated_top_price_void_after_gap': {k: _share(counts[f'stated_quote_{k}'], n) for k in ('any_age', '60s', '600s')},
    }


def judge(parts: list[dict], rule: dict) -> dict:
    """The registered criteria on the pooled categories of one date."""
    c, a, x = Counter(), Counter(), Counter()
    for p in parts:
        c.update(p['counts'])
        a.update(p['agree'])
        x.update(p['cross_source'])
    books = [p['extract']['book_events'] for p in parts]
    out: dict = {}

    def add(name: str, values: dict, passed):
        out[name] = values | {'pass': None if passed is None else bool(passed)}

    found = _share(sum(b['tokens_found'] for b in books), sum(b['tokens_wanted'] for b in books))
    equal_rows = all(s['footer_rows_equal_manifest'] for p in parts for s in p['extract'].values())
    add('T1_integrity', {'target_tokens_found': found, 'footer_rows_equal_manifest': equal_rows},
        equal_rows and found is not None and found >= rule['T1_integrity']['target_tokens_found_min'])
    in_day, lag = _share(c['rows_in_day'], c['rows']), _share(c['lag_within_5s'], c['lag_rows'])
    add('T2_timestamps', {'local_ts_in_day': in_day, 'lag_within_5s': lag, 'lag_negative': _share(c['lag_negative'], c['lag_rows']),
                          'rows': c['rows']},
        None if in_day is None else in_day >= rule['T2_timestamps']['local_ts_in_partition_day_min']
        and lag >= rule['T2_timestamps']['abs_lag_within_5s_min'])
    top, crossed = _share(c['change_top_equal'], c['change_compared']), _share(c['change_crossed'], c['change_compared'])
    add('T3_top_price_vs_stated', {'share': top, 'crossed': crossed, 'compared': c['change_compared'],
                                   'pruned_levels': c['pruned_levels']},
        None if top is None else top >= rule['T3_top_price_vs_stated']['min_share']
        and crossed <= rule['T3_top_price_vs_stated']['crossed_after_pruning_max'])
    snap = _share(c['snap_price_equal'], c['snap_compared'])
    add('T4_top_price_vs_next_venue_snapshot', {'share': snap, 'compared': c['snap_compared']},
        None if snap is None else snap >= rule['T4_top_price_vs_next_venue_snapshot']['min_share'])
    w10 = _share(c['snap_size_within10'], c['snap_compared'])
    add('T5_top_size_vs_next_venue_snapshot', {'within_10pct': w10, 'exact': _share(c['snap_size_exact'], c['snap_compared'])},
        None if w10 is None else w10 >= rule['T5_top_size_vs_next_venue_snapshot']['within_10pct_both_sides_min'])
    lp, ls = _share(a['l1_price_equal'], a['l1_compared']), _share(a['l1_size_within10'], a['l1_compared'])
    add('T6_l2_vs_l1', {'price_equal': lp, 'sizes_within_10pct': ls, 'sizes_exact': _share(a['l1_size_exact'], a['l1_compared']),
                        'compared': a['l1_compared']},
        None if lp is None else lp >= rule['T6_l2_vs_l1']['price_equal_min']
        and ls >= rule['T6_l2_vs_l1']['sizes_within_10pct_min'])
    m = _share(a['mirror_within_tick'], a['mirror_compared'])
    add('T7_mirror', {'within_tick': m, 'exact': _share(a['mirror_exact'], a['mirror_compared']), 'compared': a['mirror_compared']},
        None if m is None else m >= rule['T7_mirror']['ask_second_equals_1_minus_bid_first_within_one_tick_min'])
    add('T8_recorder_events', {k: v for k, v in sorted(c.items()) if k.startswith(('status_', 'seq_', 'book_synthetic_'))}
        | {k: v for k, v in sorted(c.items()) if k.startswith('unknown_at_grid_')}
        | {'changes_while_book_unknown': c['change_while_unknown'], 'change_rows': c['change_rows'],
           'token_grid_points_known': _share(a['grid_known'], a['grid_known'] + a['grid_unknown'])}, None)
    e = _share(x['equal'], x['compared'])
    add('T9_cross_source', {'rest_quoted': x['rest_quoted'], 'compared': x['compared'], 'equal': e},
        None if e is None else e >= rule['T9_cross_source']['files_vs_rest_quote_equal_min'])
    return out


def run(date: str) -> dict:
    reg = acquire.registration()
    parts = [one_category(date, category) for category in reg['requests']['categories']]
    after: Counter = Counter()
    for category in reg['requests']['categories']:
        after.update(post_hoc(date, category))
    return {'date': date, 'categories': parts, 'criteria': judge(parts, reg['technical_criteria']),
            'post_hoc': post_hoc_summary(after)}


def verdicts(criteria: dict, t11_pass: bool) -> dict:
    prices = all(criteria[k]['pass'] for k in ('T1_integrity', 'T2_timestamps', 'T3_top_price_vs_stated',
                                               'T4_top_price_vs_next_venue_snapshot', 'T7_mirror')) and t11_pass
    return {'prices_usable': bool(prices),
            'quantities_usable': bool(prices and criteria['T5_top_size_vs_next_venue_snapshot']['pass'])}
