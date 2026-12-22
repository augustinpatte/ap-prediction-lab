"""The provider-independent data interface. A provider turns whatever it receives into these three things; the engine knows
nothing else about it.

Two clocks on every event, never mixed up:
  src_ms   when the book was stamped by the source (exchange or recorder). Quote age and the fill rule use this one.
  recv_ms  when this process received it. A decision may use only what was received by then.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Iterable, Protocol

KINDS = ('book', 'delta', 'trade', 'status', 'tick')


@dataclass(frozen=True)
class Event:
    token: str
    kind: str                       # one of KINDS
    src_ms: int
    recv_ms: int
    seq: int = 0
    bids: tuple = ()                # book: ((price, size), ...)
    asks: tuple = ()
    side: str | None = None         # delta: 'buy' (bid side) or 'sell' (ask side)
    price: float | None = None
    size: float | None = None
    best_bid: float | None = None   # the top of book the row itself states
    best_ask: float | None = None
    status: str | None = None       # status: 'gap_start', 'live_resume', 'stale'

    def key(self) -> tuple:
        """Identity for duplicate detection: the same row delivered twice has the same key."""
        return (self.token, self.kind, self.src_ms, self.seq, self.side, self.price, self.size, self.status, self.bids, self.asks)


@dataclass(frozen=True)
class MarketInfo:
    cid: str
    tokens: tuple                   # (first outcome, second outcome)
    slug: str
    end_ts: int | None              # scheduled end, seconds
    category: str | None = None
    tags: tuple = ()
    event_id: str | None = None
    start_ts: int | None = None     # None: unknown, the age rule then counts from first_seen_ms
    first_seen_ms: int = 0


@dataclass(frozen=True)
class Capabilities:
    """What a provider really offers. Recorded in every run so that results are never read as more than they are."""
    name: str
    full_book_stream: bool          # every book change pushed as it happens
    book_polling: bool
    max_tokens_per_request: int = 0
    requests_per_month: int = 0
    covers_every_market: bool = False
    notes: tuple = field(default_factory=tuple)


class Provider(Protocol):
    def capabilities(self) -> Capabilities: ...

    def discover(self, now_ms: int) -> tuple[list, bool]:
        """(MarketInfo seen now, whether the listing was shown complete)."""

    def fetch(self, tokens: list, from_ms: int, to_ms: int, now_ms: int) -> tuple[Iterable[Event], bool]:
        """(events of the window in receipt order, complete)."""
