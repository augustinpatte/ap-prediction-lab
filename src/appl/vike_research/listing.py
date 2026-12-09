"""Bounded, deterministic reading of the market listing rows whose end date falls inside a date zone (amendment REPLAY-1-A17).

What the provider documents (vike.io changelog, read 2026-12-09, a paraphrase and not a quote): `/v1/polymarket/markets` takes
`limit` (at most 100) and `offset` (0 to 10,000); rows come newest `end_date` first; with an offset, rows of equal `end_date` follow
`condition_id`. What a bounded check on 2026-12-09 showed (reports/vike_replay_readiness/listing_pagination_check.json):

  * the order by `end_date` held on every page;
  * the first page, with or without an explicit offset 0, does NOT follow the `condition_id` tie-break, and its last rows change
    between two identical calls: a group of equal end dates cut by a page edge can come back with different members on the next page
    (a row seen twice, another never seen);
  * pages at an offset above 0 repeated identically.

So the tie-break is never relied on. A group of rows with one end date is trusted complete only when one single page shows it
between a row that ends later and a row that ends earlier (or at the very top of the listing, or in the short page that ends the
listing). The reader locates the zone by galloping and bisecting on the end date alone (which depends on no tie order), then reads
forward, each page starting one row before the last group of the previous page, until a row that ends before the zone has been seen.
Everything is bounded: a per-reader request budget, the offset limit, and a faults list that makes the result incomplete.

A result that is not complete says so and names why. It is never silently used as if it were the whole listing.
"""
from __future__ import annotations

import collections
from dataclasses import dataclass, field

from .client import Stop, Vike

PATH = '/v1/polymarket/markets'
PAGE, OFFSET_MAX = 100, 10_000


class _Fault(RuntimeError):
    """A reason the reading cannot be trusted or continued. Carries the fault name."""


@dataclass
class Found:
    rows: list = field(default_factory=list)          # rows of the complete groups of the zones, one per condition id
    complete: bool = True
    faults: list = field(default_factory=list)
    requests: int = 0
    stopped: str | None = None                        # a Stop of the client: quota, cap, latch, refusal
    notes: dict = field(default_factory=dict)         # diagnostics that do not make the result incomplete

    def summary(self) -> dict:
        return {'complete': self.complete, 'requests': self.requests, 'rows': len(self.rows), 'faults': self.faults,
                'stopped': self.stopped, 'notes': self.notes}


class Budget:
    """Requests that listing may spend in one run, shared by its readers. Spending is deterministic: it follows the reading order."""

    def __init__(self, cap: int):
        self.cap, self.spent = cap, 0

    @property
    def left(self) -> int:
        return max(0, self.cap - self.spent)


class Reader:
    """One query. Pages are remembered by offset, so no offset is requested twice in a run."""

    def __init__(self, vike: Vike, label: str, query: str, params: dict | None = None, *, budget: Budget, max_requests: int,
                 limit: int = PAGE):
        if not 1 <= limit <= PAGE:
            raise ValueError('limit is 1 to 100')
        self.vike, self.label, self.limit = vike, label, limit
        self.base = {'query': query} | (params or {})
        self.budget, self.max_requests = budget, max_requests
        self.requests = 0
        self.pages: dict = {}                         # offset -> rows
        self.ends: dict = {}                          # absolute index -> end date (ms), from every page read
        self.end_of: dict = {}                        # condition id -> end date (ms)
        self.size_max: int | None = None              # the listing has at most this many rows
        self.complete_groups: dict = {}               # end date -> {condition id: row}, seen between a later and an earlier end
        self.partial_groups: dict = {}                # end date -> {condition id: row}, seen cut by a page edge only
        self.notes: collections.Counter = collections.Counter()

    # -- one page -------------------------------------------------------------------------------------------------------------
    def fetch(self, offset: int) -> list:
        if offset in self.pages:
            return self.pages[offset]
        if offset > OFFSET_MAX:
            raise _Fault('offset_limit_reached')
        if self.requests >= self.max_requests or not self.budget.left:
            raise _Fault('listing_request_budget_spent')
        self.requests += 1
        self.budget.spent += 1
        params = self.base | {'limit': self.limit} | ({'offset': offset} if offset else {})     # the first page carries no offset
        rows = self.vike.get(f'{self.label} @{offset}', PATH, params, fresh=True)
        self.check(offset, rows)
        self.pages[offset] = rows
        for i, row in enumerate(rows):
            self.ends[offset + i] = row['end_date']
            self.end_of[row['condition_id']] = row['end_date']
        if len(rows) < self.limit:                    # the short page ends the listing
            self.size_max = offset + len(rows)
        self.group(offset, rows)
        return rows

    def check(self, offset: int, rows: list) -> None:
        """Faults: a row without an end date, end dates not newest first, an identity twice in one page, a page that is a repeat of
        another offset, an order that contradicts an earlier page. Equal end dates out of condition-id order are only counted."""
        if not isinstance(rows, list) or any(not isinstance(r, dict) or not isinstance(r.get('end_date'), int) or not r.get('condition_id')
                                             for r in rows):
            raise _Fault('row_without_end_date_or_identity')
        ids = [r['condition_id'] for r in rows]
        if len(set(ids)) != len(ids):
            raise _Fault('duplicate_identity_within_a_page')
        ends = [r['end_date'] for r in rows]
        if any(later > earlier for earlier, later in zip(ends, ends[1:])):
            raise _Fault('end_dates_not_newest_first')
        if rows and any(other and [r['condition_id'] for r in other] == ids for o, other in self.pages.items() if o != offset):
            raise _Fault('repeated_page')             # the provider answered another offset with the same rows
        merged = sorted(self.ends.items() | {(offset + i, e) for i, e in enumerate(ends)})
        if any(a[0] == b[0] or b[1] > a[1] for a, b in zip(merged, merged[1:])):
            raise _Fault('order_changed_between_pages')
        if offset > 0:
            for _, run in self.runs(rows):
                if [r['condition_id'] for r in run] != sorted(r['condition_id'] for r in run):
                    self.notes['tie_order_not_by_condition_id'] += 1
        if any(self.end_of.get(r['condition_id'], r['end_date']) != r['end_date'] for r in rows):
            raise _Fault('identity_with_two_end_dates')

    @staticmethod
    def runs(rows: list):
        """[(index of the first row, rows)] of consecutive rows with one end date."""
        out: list = []
        for i, r in enumerate(rows):
            if out and out[-1][1][0]['end_date'] == r['end_date']:
                out[-1][1].append(r)
            else:
                out.append((i, [r]))
        return out

    def group(self, offset: int, rows: list) -> None:
        runs = self.runs(rows)
        for n, (_, run) in enumerate(runs):
            end = run[0]['end_date']
            above = n > 0 or offset == 0              # something that ends later precedes it, or it is the top of the listing
            below = n < len(runs) - 1 or len(rows) < self.limit
            known = {r['condition_id']: r for r in run}
            if above and below:
                if end in self.complete_groups and set(self.complete_groups[end]) != set(known):
                    raise _Fault('group_seen_complete_twice_with_different_members')
                self.complete_groups[end] = known
            else:
                self.partial_groups.setdefault(end, {}).update(known)
                if end in self.complete_groups:
                    self.notes['overlap_rows'] += len(known)

    # -- where a zone starts ----------------------------------------------------------------------------------------------------
    def locate(self, upper: int) -> int:
        """First absolute index whose end date is before `upper` (the size of the listing if there is none)."""
        gallop = 0
        while True:
            lo = max((i for i, e in self.ends.items() if e >= upper), default=-1)           # the answer is above lo
            hi = min([i for i, e in self.ends.items() if e < upper] + ([self.size_max] if self.size_max is not None else []),
                     default=None)                                                         # and at or below hi
            if hi is not None and hi == lo + 1:
                return hi
            if hi is None:
                probe = lo + 1 + gallop
                gallop = PAGE if not gallop else gallop * 2
                if probe > OFFSET_MAX:
                    if lo + 1 > OFFSET_MAX:
                        raise _Fault('offset_limit_reached')
                    probe = OFFSET_MAX
            else:
                gap = hi - (lo + 1)
                probe = lo + 1 if gap < self.limit else lo + 1 + (gap - self.limit) // 2
            before = len(self.ends), self.size_max
            self.fetch(probe)                                                              # an empty page sets size_max = probe
            if (len(self.ends), self.size_max) == before:
                raise _Fault('no_progress_locating_the_zone')

    # -- one zone ---------------------------------------------------------------------------------------------------------------
    def read_zone(self, lower: int, upper: int) -> None:
        """Make every end-date group in [lower, upper) complete, or raise _Fault."""
        start_of_zone = self.locate(upper)
        if self.size_max is not None and start_of_zone >= self.size_max:
            return                                                                    # no row ends before `upper`: the zone is empty
        containing = [o for o, rows in self.pages.items() if o < start_of_zone < o + len(rows) or (o == start_of_zone == 0 and rows)]
        offset = max(containing) if containing else max(0, start_of_zone - 1)         # nearest page that shows a row before the zone
        while True:
            rows = self.fetch(offset)
            if len(rows) < self.limit or rows[-1]['end_date'] < lower:
                return                                                                # the end, or a row before the zone is on the page
            runs = self.runs(rows)
            nxt = offset + runs[-1][0] - 1                                            # one row before the last group
            if nxt <= offset:                                                         # the last group fills the page: it cannot be interior
                offset = self.read_large_group(runs[-1][1][0]['end_date'])
            else:
                offset = nxt

    def read_large_group(self, end: int) -> int:
        """A group of equal end dates too big for one page. Pages above offset 0 are documented to order equal end dates by condition id
        and the check of 2026-12-09 found them so. The group is read from its first index in consecutive pages, and accepted only if
        the condition ids come out strictly ascending across the whole group, which proves no row was skipped or repeated at a page
        edge. Returns the offset of the group's last row, where reading continues. Never used at the top of the listing, whose first page
        has no such order."""
        start = self.locate(end + 1)                                                  # first index whose end date is `end` or earlier
        if start == 0:
            raise _Fault('group_larger_than_a_page_at_the_top')
        members, offset = [], start
        while True:
            page = self.fetch(offset)
            if offset == start and (not page or page[0]['end_date'] != end):
                raise _Fault('large_group_not_where_it_was_located')
            inside = [r for r in page if r['end_date'] == end]
            members += inside
            if len(inside) < len(page) or len(page) < self.limit:                     # a row ending earlier, or the end of the listing
                break
            offset += self.limit
        ids = [r['condition_id'] for r in members]
        if any(a >= b for a, b in zip(ids, ids[1:])):
            raise _Fault('tie_order_unexpected_in_a_large_group')
        self.complete_groups[end] = {r['condition_id']: r for r in members}
        self.notes['large_group_rows'] += len(members)
        return start + len(members) - 1

    def collect(self, zones: list) -> Found:
        out = Found()
        try:
            for lower, upper in zones:
                self.read_zone(lower, upper)
        except _Fault as fault:
            out.faults.append(str(fault))
        except Stop as exc:
            out.stopped = str(exc)
        wanted = sorted({e for e in list(self.complete_groups) + list(self.partial_groups)
                         if any(lower <= e < upper for lower, upper in zones)}, reverse=True)
        rows: dict = {}
        for end in wanted:
            if end in self.complete_groups:
                rows.update(self.complete_groups[end])
            else:
                out.faults.append(f'group_not_shown_complete:{end}')
        # A faulty or interrupted reading proves nothing about groups it never reached: only what was shown complete is returned.
        out.rows = sorted(rows.values(), key=lambda r: (-r['end_date'], r['condition_id']))
        out.complete = not out.faults and out.stopped is None
        out.requests = self.requests
        out.notes = dict(self.notes) | {'pages': len(self.pages)}
        return out


def read(vike: Vike, label: str, query: str, zones: list, *, budget: Budget, max_requests: int, params: dict | None = None) -> Found:
    """Rows of the listing of `query` that end inside any (lower_ms, upper_ms) zone, complete or flagged incomplete."""
    return Reader(vike, label, query, params, budget=budget, max_requests=max_requests).collect(zones)
