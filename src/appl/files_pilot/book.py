"""Order-book reconstruction from book_events rows, one token at a time (registration, `reconstruction`).

Prices are integers in ten-thousandths. The book is either KNOWN or UNKNOWN: it becomes known only at a full `book` row and is
lost on a recorder gap, a stale marker, or a jump or fall of the recorder's `seq`. An unknown book answers no query.
`seq` counts frames the recorder applied. It is not a venue sequence number and cannot reveal a message the venue sent and the
recorder never received.
"""
from __future__ import annotations

import json
from bisect import bisect_left, insort

ONE = 10_000


def key(price) -> int:
    return int(round(float(price) * ONE))


class Side:
    """One ladder: sorted price keys and their sizes."""

    def __init__(self, levels=()):
        self.size = {key(p): float(s) for p, s in levels if float(s) > 0}
        self.price = sorted(self.size)

    def set(self, k: int, size: float) -> None:
        if size > 0:
            if k not in self.size:
                insort(self.price, k)
            self.size[k] = size
        elif self.size.pop(k, None) is not None:
            del self.price[bisect_left(self.price, k)]

    def copy(self) -> 'Side':
        out = Side()
        out.size, out.price = dict(self.size), list(self.price)
        return out


class Book:
    def __init__(self):
        self.bids, self.asks = Side(), Side()
        self.known, self.seq, self.pruned = False, None, 0

    def snapshot(self, bids: str, asks: str) -> None:
        self.bids, self.asks = Side(json.loads(bids or '[]')), Side(json.loads(asks or '[]'))
        self.known = True

    def change(self, side: str, price, size, best_bid, best_ask) -> None:
        (self.bids if side == 'buy' else self.asks).set(key(price), float(size))
        bid, ask = key(best_bid), key(best_ask)
        if bid or ask:                                              # the venue's stated top: levels beyond it are gone
            while self.bids.price and self.bids.price[-1] > bid:
                del self.bids.size[self.bids.price.pop()]
                self.pruned += 1
            if ask:
                while self.asks.price and self.asks.price[0] < ask:
                    del self.asks.size[self.asks.price.pop(0)]
                    self.pruned += 1

    def check_seq(self, seq: int) -> str | None:
        """Call for every book and price_change row, before applying it. Returns why the book was lost, if it was."""
        why = None
        if seq and self.seq is not None and not self.seq <= seq <= self.seq + 1:
            why = 'seq_fall' if seq < self.seq else 'seq_jump'
            self.known = False
        if seq:
            self.seq = seq
        return why

    def top(self) -> tuple:
        """(best bid, best ask, size at bid, size at ask); None for an empty side."""
        b = self.bids.price[-1] if self.bids.price else None
        a = self.asks.price[0] if self.asks.price else None
        return (b, a, self.bids.size.get(b), self.asks.size.get(a))

    def ladder(self, depth: int = 50) -> tuple[list, list]:
        return ([(p, self.bids.size[p]) for p in self.bids.price[::-1][:depth]],
                [(p, self.asks.size[p]) for p in self.asks.price[:depth]])


def two_sided(state) -> bool:
    return state is not None and state[0] is not None and state[1] is not None and state[0] < state[1]


def agrees(top: tuple, stated_bid, stated_ask) -> bool:
    bid, ask = key(stated_bid), key(stated_ask)
    ok_bid = (top[0] is None and bid == 0) or top[0] == bid
    ok_ask = (top[1] is None and ask in (0, ONE)) or top[1] == ask
    return ok_bid and ok_ask


def walk(asks: list, dollars: float) -> tuple[float, float] | None:
    """(shares, average price) of spending `dollars` up the recorded asks; None when the recorded depth cannot fill it."""
    left, shares = dollars, 0.0
    for price, size in asks:
        p = price / ONE
        take = min(size, left / p)
        shares += take
        left -= take * p
        if left <= 1e-9:
            return shares, dollars / shares
    return None
