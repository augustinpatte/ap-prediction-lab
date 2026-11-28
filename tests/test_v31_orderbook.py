"""Order-book normalization and sampling (section 6). Synthetic books: they prove the checks, not the live service."""
import pytest

from appl.v31 import orderbook as O


def raw(bids, asks, ts="1795821096790", tick="0.01", **kw):
    return {"timestamp": ts, "hash": "h", "tick_size": tick, "min_order_size": "5", "last_trade_price": "0.50",
            "bids": [{"price": str(p), "size": str(s)} for p, s in bids], "asks": [{"price": str(p), "size": str(s)} for p, s in asks], **kw}


def test_levels_are_sorted_from_a_copy_and_the_raw_order_is_reported():
    nb = O.normalize_book(raw([(0.01, 5), (0.40, 100), (0.45, 50)], [(0.99, 9), (0.60, 30), (0.50, 20)]))
    assert nb["best_bid"] == 0.45 and nb["best_ask"] == 0.50 and nb["raw_order"] == {"bids_ascending": True, "asks_descending": True}
    assert nb["bids"][0][0] == 0.45 and nb["asks"][0][0] == 0.50 and nb["spread"] == pytest.approx(0.05) and nb["mid"] == pytest.approx(0.475)


def test_defects_are_flagged_not_repaired():
    nb = O.normalize_book(raw([(0.40, 10), (0.40, 5), (0.405, 1)], [(0.50, -1), (1.2, 4)]))
    f = nb["flags"]
    assert f["duplicate_bid_price_levels"] == 1 and f["bid_price_off_tick"] == 1 and f["ask_nonpositive_size"] == 1 and f["ask_price_outside_open_unit_interval"] == 1


def test_crossed_locked_one_sided_and_empty_books():
    assert O.normalize_book(raw([(0.60, 1)], [(0.50, 1)]))["crossed"] and not O.normalize_book(raw([(0.60, 1)], [(0.50, 1)]))["two_sided"]
    assert O.normalize_book(raw([(0.50, 1)], [(0.50, 1)]))["locked"]
    one = O.normalize_book(raw([], [(0.50, 1)]))
    assert one["one_sided"] and one["spread"] is None and one["mid"] is None
    assert O.normalize_book(raw([], []))["empty"]


def test_timestamp_unit_is_detected_and_age_uses_milliseconds_only():
    ms = O.normalize_book(raw([(0.4, 1)], [(0.5, 1)], ts="1795821096790"), recv_ms=1795821097790)
    assert ms["srv_ts_unit"] == "ms" and ms["age_ms"] == 1000
    s = O.normalize_book(raw([(0.4, 1)], [(0.5, 1)], ts="1795821096"), recv_ms=1795821097790)
    assert s["srv_ts_unit"] == "s" and s["age_ms"] is None             # a seconds value is never subtracted as if it were ms


def test_complementary_books_obey_the_mirror_law_and_disagreement_is_reported_in_ticks():
    a = O.normalize_book(raw([(0.40, 1)], [(0.45, 1)]))
    b = O.normalize_book(raw([(0.55, 1)], [(0.60, 1)]))               # 1 - 0.45 = 0.55 bid, 1 - 0.40 = 0.60 ask
    assert O.complement_check(a, b, 0.01)["exact"]
    c = O.normalize_book(raw([(0.52, 1)], [(0.60, 1)]))
    r = O.complement_check(a, c, 0.01)
    assert not r["exact"] and r["ask_a_minus_mirror_ticks"] == pytest.approx(-3.0) and not r["within_one_tick"]


def test_content_hash_depends_on_levels_not_on_the_exchange_hash():
    a = O.normalize_book(raw([(0.4, 1)], [(0.5, 1)], ts="1"))
    b = dict(O.normalize_book(raw([(0.4, 1)], [(0.5, 1)], ts="2")))
    c = O.normalize_book(raw([(0.4, 2)], [(0.5, 1)]))
    assert O.content_hash(a) == O.content_hash(b) != O.content_hash(c)


def test_sampling_is_deterministic_stratified_and_never_uses_outcomes():
    pool = {f"c{i}": {"condition_id": f"c{i}", "gamma_price0": (i % 10) / 10 + 0.05, "volume24hr": [0, 500, 20_000, 900_000][i % 4], "event_id": "e"} for i in range(200)}
    s1, s2 = O.stratified_sample(pool, 7, per_cell=3), O.stratified_sample(pool, 7, per_cell=3)
    assert [m["condition_id"] for m in s1] == [m["condition_id"] for m in s2]
    assert {m["stratum"]["activity"] for m in s1} == {0, 1, 2, 3} and all(sum(1 for m in s1 if m["stratum"] == st["stratum"]) <= 3 for st in s1)
    assert [m["condition_id"] for m in O.stratified_sample(pool, 8, per_cell=3)] != [m["condition_id"] for m in s1]
    assert O.activity_band(0) == 0 and O.activity_band(1000) == 1 and O.activity_band(1000.1) == 2 and O.activity_band(50_000.1) == 3
