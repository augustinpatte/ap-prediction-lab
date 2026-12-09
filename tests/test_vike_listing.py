"""Bounded pagination of the market listing (amendment REPLAY-1-A17). A fake provider reproduces what the 2026-12-09 check showed:
rows newest end date first, the first page NOT in condition-id order among equal end dates (and different from the next page's view
of the same rows), later pages in condition-id order. No network."""
from __future__ import annotations

import hashlib
import random
from datetime import date

import pytest

from appl.vike_research import listing
from appl.vike_research.client import Stop, day_ms

DAY = 86_400_000


def row(cid: int, end: int) -> dict:
    return {'condition_id': f'0x{cid:08x}', 'slug': f'm-{cid}', 'end_date': end, 'token_ids': [str(cid * 2), str(cid * 2 + 1)]}


class Provider:
    """A listing of rows. `quirk`: first page orders equal end dates by a hash, the rest by condition id (as observed)."""

    def __init__(self, rows, quirk=True, ignore_offset=False, scramble=None):
        self.rows, self.quirk, self.ignore_offset, self.scramble = list(rows), quirk, ignore_offset, scramble
        self.calls = []

    def ordered(self, first_page: bool) -> list:
        def key(r):
            tie = (hashlib.sha256(r['condition_id'].encode()).hexdigest() if first_page and self.quirk else r['condition_id'])
            return (-r['end_date'], tie)
        return sorted(self.rows, key=key)

    def get(self, label, path, params, fresh=False):
        assert path == '/v1/polymarket/markets' and fresh
        limit, offset = int(params['limit']), int(params.get('offset', 0))
        assert 1 <= limit <= 100 and 0 <= offset <= 10_000, 'the provider answers 400 outside these'
        self.calls.append(offset)
        if self.ignore_offset:
            return self.ordered(True)[:limit]
        rows = self.ordered(offset == 0)[offset:offset + limit]
        if self.scramble and rows:
            rows = self.scramble(rows)
        return rows


def listing_of(sizes: dict) -> list:
    """sizes: end date (ms) -> number of rows."""
    out, n = [], 0
    for end, count in sizes.items():
        for _ in range(count):
            n += 1
            out.append(row(n * 7919 % 1_000_003, end))
    return out


def zone(d: date, days: int = 1):
    return day_ms(d), day_ms(d) + days * DAY


def truth(rows, zones):
    return {r['condition_id'] for r in rows if any(lo <= r['end_date'] < hi for lo, hi in zones)}


def run(provider, zones, cap=60, per=20):
    return listing.read(provider, 'test', 'word', zones, budget=listing.Budget(cap), max_requests=per, params={'active': 'true'})


# --- the truncation that the first page alone causes ---------------------------------------------------------------------------
def test_wanted_rows_beyond_the_first_page_are_found_and_the_old_single_page_would_have_missed_them():
    far = {day_ms(date(2027, 1, 1)) + i * DAY: 3 for i in range(60)}              # 180 rows that end after the zone
    near = {day_ms(date(2026, 12, 10)) + 12 * 3_600_000: 11, day_ms(date(2026, 12, 16)) + 12 * 3_600_000: 7}
    rows = listing_of(far | near)
    p = Provider(rows)
    zones = [zone(date(2026, 12, 16)), zone(date(2026, 12, 10))]
    first_page = {r['condition_id'] for r in p.ordered(True)[:100]}
    assert not truth(rows, zones) & first_page                                      # one page sees none of them
    got = run(p, zones)
    assert got.complete and {r['condition_id'] for r in got.rows} == truth(rows, zones) and len(got.rows) == 18
    assert got.requests <= 8                                                         # gallop and bisect, not 300 rows of paging


@pytest.mark.parametrize('seed', range(60))
def test_random_listings_are_read_exactly_with_the_observed_tie_order_quirk(seed):
    rnd = random.Random(seed)
    base = day_ms(date(2026, 12, 10))
    sizes = {}
    for _ in range(rnd.randint(1, 70)):
        sizes[base + rnd.randint(-5, 120) * DAY // 2] = rnd.choice([1, 1, 2, 5, 11, 23, 38, 60, 98, 99, 100, 101, 130, 260])
    rows = listing_of(sizes)
    rnd.shuffle(rows)
    zones = [zone(date(2026, 12, 16)), zone(date(2026, 12, 10))]
    p = Provider(rows)
    got = run(p, zones, cap=200, per=60)
    ids = [r['condition_id'] for r in got.rows]
    assert len(ids) == len(set(ids)), 'a row twice'
    if 'group_larger_than_a_page_at_the_top' in got.faults:
        assert set(ids) <= truth(rows, zones) and not got.complete        # the one refusal: a group of 100 or more at the very top
        return
    assert set(ids) == truth(rows, zones), f'rows missing or extra, calls {p.calls}'
    assert got.complete and not got.faults
    assert len(set(p.calls)) == len(p.calls), 'an offset requested twice'
    pages_to_scan = -(-len(rows) // 100)
    assert got.requests <= max(3, pages_to_scan + 6)


def test_a_group_cut_by_the_first_page_edge_comes_back_whole():
    """The failure that was seen on 2026-12-09: the same end date straddles the edge of page 0 and shows different members there."""
    end = day_ms(date(2026, 12, 10)) + 43_200_000
    rows = listing_of({end + DAY: 90, end: 30, end - DAY: 5})
    p = Provider(rows)
    p0 = {r['condition_id'] for r in p.ordered(True)[:100]}
    p1 = {r['condition_id'] for r in p.ordered(False)[90:190]}
    assert (p0 & p1) and truth(rows, [zone(date(2026, 12, 10))]) != p0 & truth(rows, [zone(date(2026, 12, 10))])   # edge group is unstable
    got = run(p, [zone(date(2026, 12, 10))])
    assert got.complete and {r['condition_id'] for r in got.rows} == truth(rows, [zone(date(2026, 12, 10))]) and len(got.rows) == 30


def test_the_zone_in_the_first_page_costs_one_request():
    rows = listing_of({day_ms(date(2026, 12, 11)): 4, day_ms(date(2026, 12, 10)): 4, day_ms(date(2026, 12, 9)): 4})
    p = Provider(rows)
    got = run(p, [zone(date(2026, 12, 10))])
    assert got.complete and len(got.rows) == 4 and got.requests == 1 and p.calls == [0]


def test_an_empty_zone_and_an_empty_listing_are_complete():
    p = Provider(listing_of({day_ms(date(2027, 1, 1)): 150}))
    got = run(p, [zone(date(2026, 12, 10))])
    assert got.complete and got.rows == []
    assert run(Provider([]), [zone(date(2026, 12, 10))]).complete


# --- the faults ---------------------------------------------------------------------------------------------------------------
def test_a_provider_that_ignores_the_offset_is_caught_as_a_repeated_page():
    rows = listing_of({day_ms(date(2027, 1, 1)) + i * DAY: 5 for i in range(80)})
    got = run(Provider(rows, ignore_offset=True), [zone(date(2026, 12, 10))])
    assert not got.complete and 'repeated_page' in got.faults and got.rows == []


def test_end_dates_out_of_order_are_a_fault():
    rows = listing_of({day_ms(date(2027, 1, 1)) + i * DAY: 5 for i in range(80)})
    got = run(Provider(rows, scramble=lambda r: list(reversed(r))), [zone(date(2026, 12, 10))])
    assert not got.complete and 'end_dates_not_newest_first' in got.faults


def test_an_identity_twice_in_a_page_is_a_fault():
    rows = listing_of({day_ms(date(2026, 12, 10)): 3})
    got = run(Provider(rows, scramble=lambda r: r + r[:1]), [zone(date(2026, 12, 10))])
    assert not got.complete and 'duplicate_identity_within_a_page' in got.faults


def test_a_listing_that_changes_between_pages_is_a_fault():
    rows = listing_of({day_ms(date(2027, 1, 1)) + i * DAY: 5 for i in range(80)})
    p = Provider(rows)
    original = p.get

    def moving(label, path, params, fresh=False):
        out = original(label, path, params, fresh)
        if len(p.calls) >= 2:                          # rows that end later appear after the first probe: everything shifts
            p.rows = [r | {'end_date': r['end_date'] + 40 * DAY} for r in p.rows]
        return out
    p.get = moving
    got = run(p, [zone(date(2026, 12, 10))])
    assert not got.complete and got.faults


def test_the_request_budget_bounds_the_reading_and_the_result_says_incomplete():
    rows = listing_of({day_ms(date(2027, 1, 1)) + i * DAY: 5 for i in range(1200)} | {day_ms(date(2026, 12, 10)): 5})
    got = run(Provider(rows), [zone(date(2026, 12, 10))], cap=3, per=3)
    assert not got.complete and 'listing_request_budget_spent' in got.faults and got.requests == 3
    shared = listing.Budget(2)
    a = listing.read(Provider(rows), 'a', 'w', [zone(date(2026, 12, 10))], budget=shared, max_requests=50)
    assert shared.spent == 2 and not a.complete


def test_the_offset_limit_is_never_exceeded():
    rows = listing_of({day_ms(date(2027, 1, 1)) + i * 60_000: 1 for i in range(10_400)} | {day_ms(date(2026, 12, 10)): 4})
    p = Provider(rows)
    got = run(p, [zone(date(2026, 12, 10))], cap=100, per=100)
    assert max(p.calls) <= 10_000 and not got.complete and 'offset_limit_reached' in got.faults


@pytest.mark.parametrize('size', [99, 100, 101, 130, 260])
def test_a_group_of_the_zone_larger_than_a_page_is_read_whole_by_the_condition_id_order(size):
    rows = listing_of({day_ms(date(2026, 12, 11)): 3, day_ms(date(2026, 12, 10)) + 1: size, day_ms(date(2026, 12, 9)): 3,
                       day_ms(date(2027, 1, 1)): 150})
    p = Provider(rows)
    got = run(p, [zone(date(2026, 12, 10))])
    assert got.complete and {r['condition_id'] for r in got.rows} == truth(rows, [zone(date(2026, 12, 10))]) and len(got.rows) == size
    assert got.notes['large_group_rows'] == size and len(set(p.calls)) == len(p.calls)


def test_a_large_group_that_is_the_last_of_the_listing_is_complete():
    rows = listing_of({day_ms(date(2026, 12, 11)): 3, day_ms(date(2026, 12, 10)) + 1: 140})
    got = run(Provider(rows), [zone(date(2026, 12, 10))])
    assert got.complete and len(got.rows) == 140


def test_two_large_groups_in_a_row_are_both_read_whole():
    rows = listing_of({day_ms(date(2026, 12, 11)): 3, day_ms(date(2026, 12, 10)) + 2: 120, day_ms(date(2026, 12, 10)) + 1: 110, day_ms(date(2026, 12, 9)): 3})
    got = run(Provider(rows), [zone(date(2026, 12, 10))])
    assert got.complete and len(got.rows) == 230 and {r['condition_id'] for r in got.rows} == truth(rows, [zone(date(2026, 12, 10))])


def test_a_large_group_at_the_very_top_of_the_listing_is_flagged_because_the_first_page_has_no_order():
    rows = listing_of({day_ms(date(2026, 12, 10)) + 1: 130, day_ms(date(2026, 12, 9)): 3})
    got = run(Provider(rows), [zone(date(2026, 12, 10))])
    assert not got.complete and 'group_larger_than_a_page_at_the_top' in got.faults and got.rows == []


def test_a_large_group_whose_pages_break_the_condition_id_order_is_flagged_not_trusted():
    rows = listing_of({day_ms(date(2026, 12, 11)): 3, day_ms(date(2026, 12, 10)) + 1: 130, day_ms(date(2026, 12, 9)): 3})
    p = Provider(rows)
    original = p.get

    def shuffled(label, path, params, fresh=False):
        page = original(label, path, params, fresh)
        return sorted(page, key=lambda r: (-r['end_date'], hashlib.sha256((r['condition_id'] + str(params.get('offset'))).encode()).hexdigest()))
    p.get = shuffled
    got = run(p, [zone(date(2026, 12, 10))])
    assert not got.complete and 'tie_order_unexpected_in_a_large_group' in got.faults and got.rows == []


def test_a_client_stop_keeps_what_was_complete_and_is_reported():
    rows = listing_of({day_ms(date(2026, 12, 11)): 4, day_ms(date(2026, 12, 10)): 4, day_ms(date(2026, 12, 9)): 4})
    p = Provider(rows)

    def stop(*a, **k):
        raise Stop('quota exhausted')
    p.get = stop
    got = run(p, [zone(date(2026, 12, 10))])
    assert not got.complete and got.stopped == 'quota exhausted' and got.rows == []
