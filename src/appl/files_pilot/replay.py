"""Offline, streaming replay of one token's rows: the registered counters (T2 to T5, T8) and the book states at query times.

Rows are fed one by one and never accumulated, so memory does not grow with the size of a file.
"""
from __future__ import annotations

from collections import Counter

from .book import Book, Side, agrees, key, two_sided

LATENCY_MS = 600_000


class TokenReplay:
    """`grid` are query instants in epoch ms, sorted. At each: the state as of the instant (the last row received at or before
    it), and the first known book received at or after the instant plus the latency."""

    def __init__(self, grid: list[int], day: tuple[int, int], counts: Counter, keep_through_gaps: bool = False):
        """`keep_through_gaps` is NOT the registered rule. It exists to measure, after the fact, what a gap marker really costs:
        the book is then kept through gap_start, stale and counter jumps, and judged by the next venue snapshot."""
        self.grid, self.day, self.n = grid, day, counts
        self.tolerant, self.why, self.gap_since_snapshot = keep_through_gaps, 'no_full_book_yet', False
        self.book = Book()
        self.states: list = [None] * len(grid)          # (top, last row ms) or None
        self.stated: list = [None] * len(grid)          # (bid, ask, row ms) as the recorder states them, or None
        self.fills: list = [None] * len(grid)           # (row ms, bid ladder, ask ladder)
        self.g = self.f = 0
        self.last = self.quote = None
        self.shadow = None                              # (book without the venue snapshot, snapshot sides, ts)
        self.same_instant = False                       # the shadow also received a change stamped at the snapshot's instant
        self.minutes: set = set()

    def _record(self, upto: int | None) -> None:
        while self.g < len(self.grid) and (upto is None or self.grid[self.g] < upto):
            if self.book.known:
                self.states[self.g] = (self.book.top(), self.last)
            else:
                self.n[f'unknown_at_grid_{self.why}'] += 1
            self.stated[self.g] = self.quote
            self.g += 1

    def _compare_shadow(self) -> None:
        if self.shadow is None:
            return
        running, (bids, asks), _, gapped = self.shadow
        self.shadow = None
        same_instant, self.same_instant = self.same_instant, False
        if not (bids.price and asks.price):
            return
        mine = running.top()
        tags = [''] + ['_after_gap'] * gapped + ['_no_same_instant_change'] * (not same_instant)
        for tag in tags:
            self.n['snap_compared' + tag] += 1
        if mine[0] == bids.price[-1] and mine[1] == asks.price[0]:
            pairs = ((mine[2], bids.size[bids.price[-1]]), (mine[3], asks.size[asks.price[0]]))
            for tag in tags:
                self.n['snap_price_equal' + tag] += 1
                self.n['snap_size_within10' + tag] += all(abs(a - b) <= 0.1 * b for a, b in pairs)
                self.n['snap_size_exact' + tag] += all(abs(a - b) <= 1e-6 for a, b in pairs)

    def feed(self, ts: int, lts: int, seq: int, kind: str, side: str, price: float, size: float, best_bid: float, best_ask: float,
             bids: str, asks: str, status: str, synthetic: int) -> None:
        n = self.n
        n['rows'] += 1
        n['rows_in_day'] += self.day[0] <= lts < self.day[1]
        self.minutes.add(lts // 60_000)
        if kind in ('price_change', 'trade'):
            lag = lts - ts
            n['lag_rows'] += 1
            n['lag_within_5s'] += abs(lag) <= 5_000
            n['lag_negative'] += lag < 0
        self._record(lts)
        if kind == 'status':
            n[f'status_{status or "empty"}'] += 1
            if status in ('gap_start', 'stale'):
                self.gap_since_snapshot = True
                self.quote = None
                if not self.tolerant:
                    self.book.known, self.why = False, 'after_gap'
                    self.shadow = None
            return
        if kind not in ('book', 'price_change'):
            return
        was_known = self.book.known
        lost = self.book.check_seq(seq)
        if lost:
            n[lost] += 1
            self.gap_since_snapshot = True
            if self.tolerant:
                self.book.known = was_known
            else:
                self.why = 'after_counter_jump'
                self.shadow = None
        if self.shadow is not None and ts != self.shadow[2]:
            self._compare_shadow()
        if kind == 'book':
            n['book_rows'] += 1
            n[f'book_synthetic_{synthetic}'] += 1
            if synthetic == 0 and self.book.known and self.shadow is None:
                running = Book()
                running.bids, running.asks, running.known = self.book.bids.copy(), self.book.asks.copy(), True
                self.book.snapshot(bids, asks)
                self.shadow = (running, (self.book.bids.copy(), self.book.asks.copy()), ts, self.gap_since_snapshot)
                self.same_instant = False
            else:
                self.book.snapshot(bids, asks)
            self.gap_since_snapshot = False
            top = self.book.top()
        else:
            n['change_rows'] += 1
            if self.book.known:
                before = self.book.pruned
                self.book.change(side, price, size, best_bid, best_ask)
                n['pruned_levels'] += self.book.pruned - before
                top = self.book.top()
                if key(best_bid) or key(best_ask):
                    n['change_compared'] += 1
                    n['change_top_equal'] += agrees(top, best_bid, best_ask)
                n['change_crossed'] += top[0] is not None and top[1] is not None and top[0] >= top[1]
            else:
                n['change_while_unknown'] += 1
            if self.shadow is not None and ts == self.shadow[2]:
                self.shadow[0].change(side, price, size, best_bid, best_ask)
                self.same_instant = True                           # that level now agrees with the snapshot by construction
        self.last = lts
        if key(best_bid) or key(best_ask):
            self.quote = (key(best_bid), key(best_ask), lts)
        if self.book.known:                                        # the first book stamped at or after decision + latency
            while self.f < len(self.grid) and lts >= self.grid[self.f] + LATENCY_MS:
                self.fills[self.f] = (lts, *self.book.ladder())
                self.f += 1

    def finish(self) -> None:
        self._compare_shadow()
        self._record(None)


class L1Replay:
    """The provider's best bid and ask file at the same query instants."""

    def __init__(self, grid: list[int]):
        self.grid, self.g = grid, 0
        self.states: list = [None] * len(grid)
        self.current = None

    def _record(self, upto: int | None) -> None:
        while self.g < len(self.grid) and (upto is None or self.grid[self.g] < upto):
            self.states[self.g] = self.current
            self.g += 1

    def feed(self, lts: int, bid: float, ask: float, bid_size: float, ask_size: float) -> None:
        self._record(lts)
        b = key(bid) if bid_size > 0 and bid > 0 else None
        a = key(ask) if ask_size > 0 and ask > 0 else None
        self.current = ((b, a, bid_size if b is not None else None, ask_size if a is not None else None), lts)

    def finish(self) -> None:
        self._record(None)


__all__ = ['TokenReplay', 'L1Replay', 'LATENCY_MS', 'two_sided', 'Side']
