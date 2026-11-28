"""Information-availability timeline (V3.1).

Eight distinct instants exist for one trade or quote. They are different quantities with different uncertainty and MUST NOT be
substituted for one another (in particular the block timestamp is never a receipt time):

  1 trade_time_ms         when the original order was placed/matched off-chain (not exposed by any public feed used here)
  2 match_time_ms         when the exchange matched it (the CLOB `timestamp` of book/trade events, milliseconds, when streamed)
  3 block_time_s          timestamp of the block that included the settlement transaction (1 s resolution)
  4 api_publish_time      when the Data API / Gamma / CLOB exposed it (not stated by any API: only an upper bound is measurable)
  5 local_recv_wall_ms    our wall clock when the response finished (wall clock: can jump)
  5b local_recv_mono_ns   our monotonic clock at the same moment (never jumps; only differences are meaningful)
  6 normalized_wall_ms    when normalization finished
  7 engine_ready_wall_ms  earliest time the deterministic engine could have used it (>= 6)
  8 next_quote_wall_ms    receipt time of the first executable quote observed afterwards

`usable_at` returns the earliest time a decision may rely on the information: the LOCAL receipt (or later), never an upstream time.
Information with no local receipt time (every historical dataset) has no usable time, which is reported, not guessed."""
from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class InfoTimes:
    trade_time_ms: int | None = None
    match_time_ms: int | None = None
    block_time_s: int | None = None
    local_recv_wall_ms: int | None = None
    local_recv_mono_ns: int | None = None
    normalized_wall_ms: int | None = None
    engine_ready_wall_ms: int | None = None
    next_quote_wall_ms: int | None = None
    uncertainty_ms: dict = field(default_factory=dict)       # e.g. {"block_time_s": 500, "local_clock_vs_exchange": 580}


class NoReceiptTime(ValueError):
    pass


def usable_at(t: InfoTimes) -> int:
    """Earliest wall-clock ms at which a decision may use this information. Raises NoReceiptTime if only upstream times exist."""
    cands = [x for x in (t.local_recv_wall_ms, t.normalized_wall_ms, t.engine_ready_wall_ms) if x is not None]
    if not cands:
        raise NoReceiptTime("no local receipt time: an upstream timestamp (block, exchange) is not a time we could have acted on")
    return max(cands)


def group_simultaneous(events: list[dict], key: str = "ts_ms", resolution_ms: int = 1) -> list[list[dict]]:
    """Group events whose timestamps are equal within the source resolution. Within a group NO order is asserted (the source cannot
    establish one); the arrival sequence is preserved only as `arrival` for audit, never used to break ties in an analysis.
    Groups are ordered by time; events keep their input position in `arrival`."""
    evs = [dict(e, arrival=i) for i, e in enumerate(events)]
    evs.sort(key=lambda e: (e[key] // resolution_ms, ))
    groups: list[list[dict]] = []
    for e in evs:
        if groups and e[key] // resolution_ms == groups[-1][0][key] // resolution_ms:
            groups[-1].append(e)
        else:
            groups.append([e])
    return groups


def out_of_order(events_in_arrival_order: list[dict], key: str = "ts_ms") -> list[int]:
    """Indices (arrival positions) of events whose timestamp is older than an event that arrived before them."""
    bad, hi = [], None
    for i, e in enumerate(events_in_arrival_order):
        if hi is not None and e[key] < hi:
            bad.append(i)
        hi = e[key] if hi is None else max(hi, e[key])
    return bad
