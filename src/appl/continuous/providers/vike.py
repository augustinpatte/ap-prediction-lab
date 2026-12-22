"""Vike: the recorded-row format, and a REST adapter that stays shut until every gate is open.

Documented facts relied on (vike.io/data/api and /data/polymarket/*, read 2026-12-22), none of them measured for freshness:
  * /v1/polymarket/events: at most 100 token ids, 24 hours and 50,000 rows a page; one page is one request;
  * /v1/polymarket/markets: at most 100 rows a page, offset at most 10,000; no category in a list row;
  * /v1/polymarket/markets/{condition_id}: category, tags and event id, one request a market.
ASSUMPTION, to be measured before activation: recorded rows become readable within seconds of their stamp. The documentation
states no delay. If it is minutes, a polled quote is always stale and this route cannot drive the scanner.

There is no WebSocket client here. Vike's documented Polymarket stream has no book channel, and a client for it would be a new
network module, which needs an owner decision.
"""
from __future__ import annotations

import json
import time
from datetime import datetime, timezone

from ...ingestion.http import AccessRefused, HTTPStatusError
from ...ingestion.vike import BASE, accounted_client
from ...multi_strategy.quota import QuotaState
from ...vike_research.client import guard_window
from .. import gates
from ..budget import Budget, Stop
from ..interface import Capabilities, Event, MarketInfo

PAGE_ROWS, TOKENS, LIST_PAGE, OFFSET_MAX = 50_000, 100, 100, 10_000
MAX_PAGES = 4


def event_of(row: dict, recv_ms: int) -> Event | None:
    """One recorded row. `local_ts` (the recorder's receipt) is the source stamp, as VIKE-REPLAY-1 reads it."""
    kind = {'book': 'book', 'price_change': 'delta', 'trade': 'trade', 'status': 'status',
            'tick_size_change': 'tick'}.get(row.get('event_type'))
    if kind is None:
        return None
    number = lambda v: None if v in (None, '') else float(v)
    levels = lambda text: tuple((float(p), float(q)) for p, q in json.loads(text or '[]'))
    return Event(token=str(row['token_id']), kind=kind, src_ms=int(row['local_ts']), recv_ms=recv_ms, seq=int(row.get('seq') or 0),
                 bids=levels(row.get('bids')) if kind == 'book' else (), asks=levels(row.get('asks')) if kind == 'book' else (),
                 side=row.get('side') or None, price=number(row.get('price')), size=number(row.get('size')),
                 best_bid=number(row.get('best_bid')), best_ask=number(row.get('best_ask')), status=row.get('status') or None)


def keep_shared_quota(quota: QuotaState, floor: int) -> None:
    """The free allowance is shared with the daily replay: stop unless one more request still leaves it `floor`."""
    last = quota.state.get('last') or {}
    remaining, reset = last.get('remaining'), last.get('reset_epoch')
    if remaining is None:
        raise Stop('the shared quota has never been observed: it cannot be protected')
    if (reset is None or quota.clock() < reset) and remaining - 1 < floor:
        raise Stop(f'shared quota {remaining}: {floor} are kept for the daily replay')


def live_transport(cfg, shared_quota: tuple):
    """The only way to the network: the project's read-only client, byte-accounted in the project ledger.
    `cfg` must be the campaign's, so that bytes count in its ledger; `shared_quota` = (its quota state file, floor)."""
    path_, floor = shared_quota

    def get(path: str, params: dict | None):
        quota = QuotaState(path_)
        keep_shared_quota(quota, floor)
        with accounted_client(cfg, f'continuous: {path}', 40_000_000, 1.0) as client:
            client.max_retries = 0
            try:
                return 200, client.get_json(f'{BASE}{path}', params), client.bytes_downloaded
            except AccessRefused:
                return 403, None, client.bytes_downloaded
            except HTTPStatusError as exc:
                return exc.response.status_code, None, client.bytes_downloaded
            except RuntimeError as exc:                      # the client reports a 429 this way once retries are off
                return (429 if '429' in str(exc) else 599), None, client.bytes_downloaded
            finally:
                quota.observe(dict(client.last_quota), f'continuous: {path}')
    return get


class VikeRest:
    def __init__(self, budget: Budget, gate_paths: tuple, transport=None, cfg=None, shared_quota: tuple | None = None, clock=None):
        """`gate_paths` = (config, registration, state, identity_registry). Without an injected transport the gates must be open and
        the shared quota named. `clock` gives the receipt time in ms; an injected transport without one keeps the caller's time."""
        if transport is None:
            gates.require(*gate_paths)
            if shared_quota is None:
                raise gates.Closed('the shared quota of the daily replay is not named')
            transport = live_transport(cfg, shared_quota)
            clock = clock or (lambda: int(time.time() * 1000))
        self.budget, self.transport, self.clock = budget, transport, clock
        self.meta: dict = {}

    def capabilities(self) -> Capabilities:
        return Capabilities('vike-rest', full_book_stream=False, book_polling=True, max_tokens_per_request=TOKENS,
                            requests_per_month=self.budget.limits['requests_per_month'], covers_every_market=False,
                            notes=('about 7,400 markets recorded, sports included (provider statement)',
                                   'recording delay not stated by the provider', 'gap statuses are rows of the tape'))

    def _get(self, path: str, params: dict | None, now_ms: int, missing_ok: bool = False):
        self.budget.spend(now_ms)
        status, body, size = self.transport(path, params)
        self.budget.received(now_ms, size)
        self.budget.answer(now_ms, status)
        if status == 404 and missing_ok:
            return None
        if status != 200:
            raise RuntimeError(f'{path}: HTTP {status}')
        return body

    def discover(self, now_ms: int, metadata_budget: int = 200) -> tuple[list, bool]:
        """Active listing rows, described by one metadata record each, newest end date first. Complete only if the listing ended
        before the offset limit and every row could be described."""
        rows, offset, complete = {}, 0, False
        while offset <= OFFSET_MAX:
            page = self._get('/v1/polymarket/markets', {'active': 'true', 'limit': str(LIST_PAGE), 'offset': str(offset)}, now_ms)
            rows.update({r['condition_id']: r for r in page})
            if len(page) < LIST_PAGE:
                # Only a listing read in one page is shown complete: the first page does not follow the provider's tie order
                # (REPLAY-1-A17), so across pages a row can be lost at the edge.
                complete = offset == 0
                break
            offset += LIST_PAGE - 1                       # one row of overlap: equal end dates have no stable order
        out = []
        for cid, row in sorted(rows.items()):
            if cid not in self.meta:
                if metadata_budget <= 0:
                    complete = False
                    continue
                metadata_budget -= 1
                got = self._get(f'/v1/polymarket/markets/{cid}', None, now_ms, missing_ok=True)   # one unknown market stops nothing
                self.meta[cid] = {k: got[0].get(k) for k in ('category', 'tags', 'event_id')} if got else {}
            meta, end = self.meta[cid], row.get('end_date')
            out.append(MarketInfo(cid=cid, tokens=tuple(str(t) for t in row['token_ids']), slug=row['slug'],
                                  end_ts=None if end is None else int(end) // 1000, category=meta.get('category'),
                                  tags=tuple(meta.get('tags') or ()), event_id=meta.get('event_id'), first_seen_ms=now_ms))
        return out, complete

    def fetch(self, tokens: list, from_ms: int, to_ms: int, now_ms: int) -> tuple[list, bool]:
        if not 1 <= len(tokens) <= TOKENS:
            raise ValueError('1 to 100 tokens')
        guard_window(from_ms, to_ms)                      # never a row of the sealed period
        params = {'token_ids': ','.join(tokens), 'from_ms': str(from_ms), 'to_ms': str(to_ms), 'limit': str(PAGE_ROWS)}
        events, cursor = [], None
        for _ in range(MAX_PAGES):
            page = self._get('/v1/polymarket/events', params | ({'cursor': cursor} if cursor else {}), now_ms)
            received = self.clock() if self.clock else now_ms          # a row is usable only once it has arrived
            events += [e for e in (event_of(r, received) for r in page['events']) if e is not None]
            if not page.get('has_more'):
                return events, True
            cursor = page.get('next_cursor')
            if not cursor:
                break
        return events, False


def utc_ms(text: str) -> int:
    return int(datetime.fromisoformat(text).replace(tzinfo=timezone.utc).timestamp() * 1000)
