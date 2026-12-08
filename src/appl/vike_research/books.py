"""One token's recorded window -> the quote at the decision, the BOOK-1 features and the first quote of the execution window.

Rules (VIKE-EXP-1): nothing after the decision enters a decision value; a `gap_start` voids what came before it; a rebuilt book
needs a snapshot inside the fetch and is dropped when its best prices disagree with the row's own; silence is never read as an
unchanged book. The second outcome is the mirror of the first token's book.
"""
from __future__ import annotations

import json
import math

LATENCY_MS, EXEC_MS, LOOKBACK_MS, MAX_AGE_MS, STALE_MS = 600_000, 60_000, 600_000, 60_000, 600_000


def ordered(rows: list) -> list:
    return sorted(rows, key=lambda e: (int(e['local_ts']), int(e['seq'])))


def _levels(text) -> dict:
    return {float(p): float(q) for p, q in json.loads(text or '[]') if float(q) > 0}


def stated_top(e: dict):
    """(bid, ask) as the row itself states them; an absent side is 0 (bid) or 1 (ask)."""
    if e['event_type'] == 'book':
        bids, asks = _levels(e.get('bids')), _levels(e.get('asks'))
        return max(bids, default=0.0), min(asks, default=1.0)
    bid, ask = float(e.get('best_bid') or 0.0), float(e.get('best_ask') or 0.0)
    return bid, (ask if ask > 0 else 1.0)


def quote_at(rows: list, t_ms: int, max_age_ms: int = MAX_AGE_MS):
    """The latest stated top at or before t, or (None, reason)."""
    last, gapped, seen = None, False, False
    for e in rows:
        if int(e['local_ts']) > t_ms:
            break
        if e['event_type'] == 'status' and e.get('status') == 'gap_start':
            gapped = last is not None
            last = None
        elif e['event_type'] in ('book', 'price_change'):
            last, gapped, seen = e, False, True
    if last is None:
        return None, 'voided_by_gap' if gapped else 'no_row_before_decision'
    age = t_ms - int(last['local_ts'])
    if age > max_age_ms:
        return None, 'stale'
    bid, ask = stated_top(last)
    if not 0 <= bid < ask <= 1:
        return None, 'crossed_or_empty'
    return {'bid': bid, 'ask': ask, 'mid': (bid + ask) / 2, 'age_s': age / 1000}, 'ok' if seen else 'no_row_before_decision'


def states(rows: list):
    """Yield (row, bids, asks) after each applied row while the rebuilt book is verified; a (row, None, None) marks a loss."""
    book = None
    for e in rows:
        kind = e['event_type']
        if kind == 'status':
            if e.get('status') == 'gap_start' and book is not None:
                book = None
                yield e, None, None
            continue
        if kind == 'book':
            book = [_levels(e.get('bids')), _levels(e.get('asks'))]
        elif kind == 'price_change':
            if book is None:
                continue
            side = {'buy': 0, 'sell': 1}.get(e.get('side'))
            if side is None:
                book = None
                yield e, None, None
                continue
            price, size = float(e['price']), float(e['size'])
            if size > 0:
                book[side][price] = size
            else:
                book[side].pop(price, None)
            bid, ask = max(book[0], default=None), min(book[1], default=None)
            if ((bid is not None and abs(bid - float(e['best_bid'])) > 1e-9)
                    or (ask is not None and abs(ask - float(e['best_ask'])) > 1e-9)):
                book = None
                yield e, None, None
                continue
        else:
            continue
        yield e, book[0], book[1]


def _snapshot(bids: dict, asks: dict):
    """Summary of a two-sided book, or None."""
    if not bids or not asks:
        return None
    b, a = max(bids), min(asks)
    if not b < a:
        return None
    qb, qa = bids[b], asks[a]
    top_b = sum(bids[p] for p in sorted(bids, reverse=True)[:5])
    top_a = sum(asks[p] for p in sorted(asks)[:5])
    mid = (a + b) / 2
    return {'bid': b, 'ask': a, 'bid_size': qb, 'ask_size': qa, 'mid': mid, 'micro': (b * qa + a * qb) / (qa + qb),
            'depth_b': top_b, 'depth_a': top_a}


def _lg(p: float) -> float:
    p = min(0.999, max(0.001, p))
    return math.log(p / (1 - p))


ODD = ('imb_top', 'imb_5', 'micro', 'mom_10m', 'flow_10m')
EVEN = ('spread', 'rel_spread', 'log_depth5', 'depth_chg', 'trades_10m', 'max_trade_share')


def features(rows: list, t_ms: int) -> dict | None:
    """BOOK-1 features at t, or None without a verified two-sided book at t."""
    upto = [e for e in rows if int(e['local_ts']) <= t_ms]
    first = last = None
    for _, bids, asks in states(upto):
        if bids is None:
            first = last = None
            continue
        snap = _snapshot(bids, asks)
        last = snap
        if first is None:
            first = snap
    if last is None or first is None:
        return None
    trades = [(float(e['size']), e.get('side')) for e in upto if e['event_type'] == 'trade' and int(e['local_ts']) > t_ms - LOOKBACK_MS]
    total = sum(s for s, _ in trades)
    signed = sum(s if side == 'buy' else -s for s, side in trades)
    depth, depth0 = last['depth_b'] + last['depth_a'], first['depth_b'] + first['depth_a']
    spread = last['ask'] - last['bid']
    return {'imb_top': (last['bid_size'] - last['ask_size']) / (last['bid_size'] + last['ask_size']),
            'imb_5': (last['depth_b'] - last['depth_a']) / depth,
            'micro': _lg(last['micro']) - _lg(last['mid']),
            'mom_10m': _lg(last['mid']) - _lg(first['mid']),
            'flow_10m': signed / total if total > 0 else float('nan'),
            'spread': spread, 'rel_spread': spread / max(min(last['mid'], 1 - last['mid']), 0.001),
            'log_depth5': math.log(depth), 'depth_chg': math.log(depth) - math.log(depth0),
            'trades_10m': math.log1p(len(trades)), 'max_trade_share': max(s for s, _ in trades) / total if total > 0 else float('nan')}


def execution_quote(rows: list, t_ms: int, latency_ms: int = LATENCY_MS, window_ms: int = EXEC_MS):
    """First verified two-sided book stated by a row received in [t+latency, t+latency+window]; never a later or older one."""
    lo, hi = t_ms + latency_ms, t_ms + latency_ms + window_ms
    for e, bids, asks in states(rows):
        at = int(e['local_ts'])
        if at > hi:
            break
        if at < lo or bids is None:
            continue
        snap = _snapshot(bids, asks)
        if snap:
            return {'ts_ms': at} | {k: snap[k] for k in ('bid', 'ask', 'bid_size', 'ask_size')}
    return None


def reading(rows: list, t: int) -> dict:
    """Everything VIKE-EXP-1 reads from one token's window around instant t (seconds)."""
    rows = ordered(rows)
    t_ms = t * 1000
    quote, why = quote_at(rows, t_ms)
    stale, _ = quote_at(rows, t_ms, STALE_MS)
    return {'quote': quote, 'quote_reason': why, 'quote_600s': stale, 'features': features(rows, t_ms), 'execution': execution_quote(rows, t_ms)}
