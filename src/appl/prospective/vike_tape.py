"""Vike event tape -> the top-of-book rows the existing paper engine already reads (appl.em1_paper.genuine.QuoteTable).

A translation layer only. It is not wired into the collector or any command, takes no decision and cannot start collection:
using it for research needs a frozen registration that names this observation method, and the provider's conditions.

Measured by VIKE-REST-PILOT-1 (reports/vike_rest/): up to 100 tokens and 24 hours per request, cursor pagination, `ts` is the venue
time and `local_ts` the recorder's receipt time (both epoch ms), and a book rebuilt from a `book` row plus `price_change` rows
reproduced the provider's own best prices and later snapshots.

Rules, all chosen so that a doubt removes rows instead of inventing them:
  * a token has no state until a `book` snapshot INSIDE the fetched window (never an older /orderbook answer);
  * a `gap_start` status drops the state until the next snapshot;
  * a change whose rebuilt best prices disagree with the row's own best_bid/best_ask drops the state until the next snapshot;
  * a row is emitted only when the top of book changes (the archive's change-only convention), stamped with receipt time;
  * `coverage` is the fetched window, so the engine never reads a state past the end of what was requested;
  * silence is NOT evidence of an unchanged book: the recorder can stop following a market without any marker. The caller keeps the
    registered maximum book age.
"""
from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone

from appl.em1_paper.genuine import QuoteTable, Source
from appl.ingestion.vike import BASE
from appl.multi_strategy.holdout_guard import require_admissible_for_evaluation

MAX_TOKENS = 100
MAX_WINDOW_MS = 24 * 3600 * 1000
EVENTS_URL = f'{BASE}/v1/polymarket/events'


class IncompleteTape(RuntimeError):
    """The window could not be read to its end. A partial window is never turned into quotes."""


def fetch_window(client, tokens, from_ms: int, to_ms: int, *, max_pages: int = 4, limit: int = 50_000, before_request=None) -> list[dict]:
    """All rows of [from_ms, to_ms) for the tokens, through ReadOnlyClient. `before_request` is the caller's quota check."""
    tokens = [str(t) for t in tokens]
    if not 1 <= len(tokens) <= MAX_TOKENS or len(set(tokens)) != len(tokens):
        raise ValueError(f'1 to {MAX_TOKENS} distinct tokens per request')
    if not 0 < to_ms - from_ms <= MAX_WINDOW_MS:
        raise ValueError('window must be positive and at most 24 hours')
    params = {'token_ids': ','.join(tokens), 'from_ms': int(from_ms), 'to_ms': int(to_ms), 'limit': int(limit)}
    rows, cursor = [], None
    for _ in range(max_pages):
        if before_request is not None:
            before_request()
        page = client.get_json(EVENTS_URL, params | ({'cursor': cursor} if cursor else {}))
        if not isinstance(page, dict) or not isinstance(page.get('events'), list):
            raise IncompleteTape('unexpected events response')
        rows.extend(page['events'])
        if not page.get('has_more'):
            return rows
        cursor = page.get('next_cursor')
        if not cursor:
            break
    raise IncompleteTape('more rows remain; narrow the window or the token list')


def _levels(text) -> dict:
    return {float(p): float(q) for p, q in json.loads(text or '[]') if float(q) > 0}


def l1_rows(events, condition_of: dict) -> tuple[list[dict], Counter]:
    """(change-only top-of-book rows in receipt order, counts of what was set aside).

    When a state is lost (gap, disagreement) an all-zero row is emitted at that instant. The engine treats it as invalid, so the quote
    from before can never be read as still in force.
    """
    books, last, out, notes = {}, {}, [], Counter()

    def emit(token, e, top):
        out.append({'token_id': token, 'condition_id': condition_of[token].lower(), 'ts': int(e['ts']), 'local_ts': int(e['local_ts']),
                    'bid': top[0], 'ask': top[1], 'bid_size': top[2], 'ask_size': top[3]})

    def lose(token, e, why):
        had = books.pop(token, None) is not None
        last.pop(token, None)
        notes[why] += 1
        if had:
            emit(token, e, (0.0, 0.0, 0.0, 0.0))

    for e in sorted(events, key=lambda e: (int(e['local_ts']), int(e['seq']), str(e['token_id']))):
        token, kind = str(e['token_id']), e['event_type']
        if token not in condition_of:
            notes['unrequested_token'] += 1
            continue
        if kind == 'status':
            if e.get('status') == 'gap_start':
                lose(token, e, 'recorder_gap')
            continue
        if kind == 'book':
            books[token] = {'buy': _levels(e.get('bids')), 'sell': _levels(e.get('asks'))}
        elif kind == 'price_change':
            if token not in books:
                notes['change_without_snapshot'] += 1
                continue
            side, price, size = e.get('side'), float(e['price']), float(e['size'])
            if side not in ('buy', 'sell'):
                raise IncompleteTape(f'unknown side in price_change: {side!r}')
            if size > 0:
                books[token][side][price] = size
            else:
                books[token][side].pop(price, None)
        else:
            continue                                   # trades and tick-size rows do not change the book
        bids, asks = books[token]['buy'], books[token]['sell']
        bid, ask = max(bids, default=None), min(asks, default=None)
        if kind == 'price_change':
            # An empty side is reported by the provider as 0 (bid) or 1 or 0 (ask); only a present side is compared.
            if ((bid is not None and abs(bid - float(e['best_bid'])) > 1e-9)
                    or (ask is not None and abs(ask - float(e['best_ask'])) > 1e-9)):
                lose(token, e, 'book_disagrees_with_provider_best')
                continue
        if bid is None or ask is None:
            notes['one_sided'] += 1
            # Keep the one-sided state visible: an invalid row, so the engine cannot carry the old two-sided quote past it.
            top = (bid or 0.0, ask or 0.0, bids.get(bid, 0.0), asks.get(ask, 0.0))
        else:
            top = (bid, ask, bids[bid], asks[ask])
        if last.get(token) == top:
            continue
        last[token] = top
        emit(token, e, top)
    return out, notes


def _day(ms: int):
    return datetime.fromtimestamp(int(ms) / 1000, timezone.utc).date()


def quote_table(events, condition_of: dict, from_ms: int, to_ms: int, source_sha256: str) -> tuple[QuoteTable, Counter]:
    """The same QuoteTable the archive replay uses, limited to the fetched window.

    This is the only door from the tape to the paper engine, so the protected holdout is enforced here: a window, a venue time or a
    receipt time dated inside it is refused (l1_rows stays usable for engineering inspection that reads no outcome).
    """
    stamps = [int(from_ms), int(to_ms) - 1] + [int(e[k]) for e in events for k in ('ts', 'local_ts')]
    require_admissible_for_evaluation(_day(min(stamps)), _day(max(stamps)), purpose='quotes for the paper engine')
    rows, notes = l1_rows(events, condition_of)
    table = QuoteTable(Source('vike-rest-event-tape', source_sha256, provider='Vike /v1/polymarket/events (personal research licence)'))
    for r in rows:
        t = table.rows.setdefault(r['token_id'], {'condition_id': r['condition_id'], 'coverage': (int(from_ms), int(to_ms)),
                                                  'local_ts': [], 'ts': [], 'bid': [], 'ask': [], 'bid_size': [], 'ask_size': []})
        for key in ('local_ts', 'ts', 'bid', 'ask', 'bid_size', 'ask_size'):
            t[key].append(r[key])
    return table, notes
