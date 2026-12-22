"""Timestamped state of one token. Same rules as the recorded-book reading of VIKE-REPLAY-1 (vike_research/books.py):

  * the QUOTE is the latest top of book stated by a row, at most MAX_AGE old: silence is never read as an unchanged book;
  * the DEPTH (needed to fill) exists only after a full snapshot, and is dropped when a row's own best prices disagree with it;
  * a gap, a disconnection or an out-of-order change voids what came before it.
"""
from __future__ import annotations

from collections import OrderedDict

from .interface import Event

MAX_AGE_MS = 60_000
DEDUPE_MEMORY = 4_000            # recent row identities kept per token


class TokenBook:
    __slots__ = ('bids', 'asks', 'top', 'top_ms', 'last', 'seen', 'invalid_reason')

    def __init__(self):
        self.bids: dict | None = None
        self.asks: dict | None = None
        self.top: tuple | None = None            # (bid, ask); an absent side is 0 or 1
        self.top_ms = 0
        self.last = (0, 0)                       # (src_ms, seq) of the last applied book row
        self.seen: OrderedDict = OrderedDict()
        self.invalid_reason: str | None = 'no_data'

    def void(self, reason: str) -> None:
        self.bids = self.asks = self.top = None
        self.invalid_reason = reason

    def apply(self, e: Event) -> str:
        """'applied', 'duplicate', 'ignored', or 'voided:<reason>'."""
        key = e.key()
        if key in self.seen:
            return 'duplicate'
        self.seen[key] = None
        while len(self.seen) > DEDUPE_MEMORY:
            self.seen.popitem(last=False)
        if e.kind == 'status':
            if e.status == 'gap_start':
                self.void('gap')
                return 'voided:gap'
            return 'ignored'
        if e.kind not in ('book', 'delta'):
            return 'ignored'
        order = (e.src_ms, e.seq)
        if order < self.last:
            if e.kind == 'book':                 # an older snapshot says nothing about now
                return 'ignored'
            self.void('out_of_order')            # a late change may have been applied over newer state: rebuild from a snapshot
            return 'voided:out_of_order'
        self.last = order
        if e.kind == 'book':
            return self._snapshot(e)
        return self._change(e)

    def _snapshot(self, e: Event) -> str:
        bids = {p: q for p, q in e.bids if q > 0}
        asks = {p: q for p, q in e.asks if q > 0}
        top = (max(bids, default=0.0), min(asks, default=1.0))
        if not _sane(*top):
            self.void('crossed_or_invalid')
            return 'voided:crossed_or_invalid'
        self.bids, self.asks, self.top, self.top_ms, self.invalid_reason = bids, asks, top, e.src_ms, None
        return 'applied'

    def _change(self, e: Event) -> str:
        if e.side not in ('buy', 'sell') or e.price is None or e.size is None or not 0 <= e.price <= 1 or e.size < 0:
            self.void('malformed_change')
            return 'voided:malformed_change'
        bid, ask = e.best_bid or 0.0, e.best_ask if e.best_ask and e.best_ask > 0 else 1.0
        if not _sane(bid, ask):
            self.void('crossed_or_invalid')
            return 'voided:crossed_or_invalid'
        self.top, self.top_ms, self.invalid_reason = (bid, ask), e.src_ms, None
        if self.bids is None:
            return 'applied'                     # a quote, but no depth until a snapshot arrives
        side = self.bids if e.side == 'buy' else self.asks
        if e.size > 0:
            side[e.price] = e.size
        else:
            side.pop(e.price, None)
        best_bid, best_ask = max(self.bids, default=None), min(self.asks, default=None)
        if (best_bid is not None and abs(best_bid - bid) > 1e-9) or (best_ask is not None and abs(best_ask - ask) > 1e-9):
            self.bids = self.asks = None         # the rebuilt depth is wrong; the stated top stays a quote
        return 'applied'

    def quote(self, now_ms: int, max_age_ms: int = MAX_AGE_MS):
        """((bid, ask), None) or (None, reason)."""
        if self.top is None:
            return None, self.invalid_reason or 'no_data'
        if self.top_ms > now_ms:
            return None, 'stamped_after_decision'
        if now_ms - self.top_ms > max_age_ms:
            return None, 'stale'
        return self.top, None

    def depth(self):
        """Verified two-sided best levels {bid, ask, bid_size, ask_size}, or None."""
        if not self.bids or not self.asks:
            return None
        b, a = max(self.bids), min(self.asks)
        if not b < a:
            return None
        return {'bid': b, 'ask': a, 'bid_size': self.bids[b], 'ask_size': self.asks[a]}


def _sane(bid: float, ask: float) -> bool:
    return 0 <= bid < ask <= 1
