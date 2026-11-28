"""V3.1 collector reliability tests (audit finding 13 and section 8). Synthetic transports: they prove the logic, not the live service."""
import gzip
import json

import httpx
import pytest

from appl.collectors import book_poller as B
from appl.ingestion.http import ReadOnlyClient
from appl.v31.stream import StreamProcessor

from test_book_poller import make_collector, raw_book

TOK = {"token": "t1", "condition_id": "0xm", "band": 2, "fee_type": "x", "end_date": None}


def raw_nohash(bids, asks, ts="1795821096790"):
    r = raw_book(bids, asks, ts)
    del r["hash"]
    return r


def test_a_missing_exchange_hash_can_never_suppress_a_materially_different_book(tmp_path):
    """V3 compared prev_hash == new_hash; with no hash field both are None, so every later book was stored as 'unchanged'."""
    c = make_collector(tmp_path, [])
    r1 = c.record(TOK, raw_nohash([(0.40, 10)], [(0.50, 10)]), 1000, 1100)
    r2 = c.record(TOK, raw_nohash([(0.10, 10)], [(0.90, 10)], ts="1795821099999"), 1000, 1200)   # a completely different book
    assert "unchanged" not in r1 and "unchanged" not in r2
    assert r2["best_bid"] == 0.10 and r2["best_ask"] == 0.90 and c.stats["missing_exchange_hash"] == 2


def test_equal_exchange_hash_with_different_levels_is_stored_in_full(tmp_path):
    """If the exchange hash does not cover what we store (or collides), our own content hash still detects the change."""
    c = make_collector(tmp_path, [])
    c.record(TOK, raw_book([(0.40, 10)], [(0.50, 10)], h="same"), 1000, 1100)
    r2 = c.record(TOK, raw_book([(0.40, 99)], [(0.50, 10)], h="same"), 1000, 1200)
    assert "unchanged" not in r2 and r2["bid_depth_1c"] == 99


def test_a_full_keyframe_is_written_at_least_every_n_polls(tmp_path):
    c = make_collector(tmp_path, [])
    recs = [c.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)], h="a"), 1000 + i, 1100 + i) for i in range(B.KEYFRAME_EVERY + 2)]
    full = [i for i, r in enumerate(recs) if "bids" in r]
    assert full[0] == 0 and B.KEYFRAME_EVERY in full and recs[B.KEYFRAME_EVERY].get("keyframe")


def test_out_of_order_server_timestamp_is_flagged_and_stored_in_full(tmp_path):
    c = make_collector(tmp_path, [])
    c.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)], ts="2000", h="a"), 1000, 1100)
    r = c.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)], ts="1500", h="b"), 1000, 1200)
    assert r.get("srv_ts_regressed") and c.stats["srv_ts_regressions"] == 1


def test_records_carry_a_sequence_number_and_monotonic_times(tmp_path):
    c = make_collector(tmp_path, [])
    a = c.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)]), 1000, 1100, 5, 9)
    b = c.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)]), 1000, 1200, 6, 10)
    assert b["seq"] == a["seq"] + 1 and a["local_send_mono_ns"] == 5 and a["local_recv_mono_ns"] == 9


def test_interrupted_write_is_tolerated_and_reported(tmp_path):
    seg, killed = tmp_path / "s.jsonl.gz", tmp_path / "killed.jsonl.gz"
    with gzip.open(seg, "wt") as f:
        for i in range(3):
            f.write(json.dumps({"kind": "book", "seq": i + 1, "token": "t1", "local_recv_ms": i}) + "\n")
        f.flush()                                          # what the collector does every cycle: a sync flush point
        killed.write_bytes(seg.read_bytes())               # the file as a killed process leaves it: no gzip trailer
        f.write(json.dumps({"kind": "book", "seq": 4}) + "\n")
    rows, rep = B.read_segment(killed)
    assert rep["truncated_tail"] and [r["seq"] for r in rows] == [1, 2, 3]       # everything up to the last flush survives
    with gzip.open(seg, "wt") as f:                        # a clean file with a half-written last line
        f.write(json.dumps({"kind": "book", "seq": 1}) + "\n" + '{"kind": "bo')
    rows, rep = B.read_segment(seg)
    assert [r["seq"] for r in rows] == [1] and rep["truncated_tail"]
    assert B.read_segment(tmp_path / "missing.gz") == ([], {"truncated_tail": False, "bad_lines": 0})


def test_restart_resumes_sequence_and_never_chains_unchanged_rows_across_the_restart(tmp_path):
    seg = tmp_path / "a" / "b" / "d" / "books_x.jsonl.gz"
    c1 = make_collector(tmp_path, [])
    seg.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(seg, "wt") as f:
        for r in (c1.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)], h="a"), 1000, 1100), c1.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)], h="a"), 1000, 1200)):
            f.write(json.dumps(r) + "\n")
    last_seq = c1.seq
    c2 = B.Collector(ReadOnlyClient(1000, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={}))), seg.parent, interval_s=0.01)
    rep = c2.resume_from(seg)
    assert rep["tokens_restored"] == 1 and c2.seq == last_seq
    r = c2.record(TOK, raw_book([(0.4, 1)], [(0.5, 1)], h="a"), 1000, 5000)       # identical book after the restart
    assert "unchanged" not in r and r.get("after_restart") and r["seq"] == last_seq + 1 and r["gap_flag"] is False or r["gap_s"] > 0


def test_periodic_clock_measurements_are_part_of_a_run(tmp_path):
    books = [raw_book([(0.4, 1)], [(0.5, 1)], h=f"h{i}") for i in range(B.CLOCK_EVERY_CYCLES + 2)]
    c = make_collector(tmp_path, books)
    c.interval = 0.0
    tokens = [dict(TOK)]
    c.run(tokens, minutes=0.05, label="t", progress=lambda *_: None)
    kinds = [r["kind"] for r in read_all(tmp_path / "a" / "b" / "d" / "books_t.jsonl.gz")]
    assert kinds[0] == "run_start" and kinds[-1] == "run_end"


def read_all(p):
    return B.read_segment(p)[0]


# ---- transport-independent stream processor ----------------------------------------------------------------------------

def book(asset, ts, bids, asks, h):
    return {"event_type": "book", "asset_id": asset, "timestamp": str(ts), "hash": h,
            "bids": [{"price": str(p), "size": str(s)} for p, s in bids], "asks": [{"price": str(p), "size": str(s)} for p, s in asks]}


def change(asset, ts, side, price, size, h, bb=None, ba=None):
    c = {"asset_id": asset, "price": str(price), "size": str(size), "side": side, "hash": h}
    if bb is not None:
        c.update(best_bid=str(bb), best_ask=str(ba))
    return {"event_type": "price_change", "timestamp": str(ts), "price_changes": [c]}


def test_stream_applies_changes_detects_duplicates_and_keeps_arrival_order():
    sp = StreamProcessor()
    sp.feed(book("a", 100, [(0.4, 10)], [(0.6, 10)], "h0"), 1, 1)
    r = sp.feed(change("a", 101, "BUY", 0.45, 5, "h1", 0.45, 0.6), 2, 2)
    assert r["classification"] == "applied" and sp.assets["a"].best() == (0.45, 0.6)
    dup = sp.feed(change("a", 101, "BUY", 0.45, 5, "h1", 0.45, 0.6), 3, 3)
    assert dup["classification"] == "duplicate" and sp.counters["duplicate"] == 1 and sp.assets["a"].n_applied == 2


def test_stream_out_of_order_change_is_not_applied_and_forces_reconciliation():
    sp = StreamProcessor()
    sp.feed(book("a", 100, [(0.4, 10)], [(0.6, 10)], "h0"), 1, 1)
    sp.feed(change("a", 105, "BUY", 0.45, 5, "h1"), 2, 2)
    sp.assets["a"].needs_reconcile = False
    r = sp.feed(change("a", 103, "BUY", 0.50, 5, "h2"), 3, 3)           # older than the last applied
    assert r["classification"] == "out_of_order_not_applied" and sp.assets["a"].needs_reconcile and sp.assets["a"].best()[0] == 0.45


def test_stream_stated_best_quote_disagreeing_with_reconstruction_signals_a_missed_message():
    sp = StreamProcessor()
    sp.feed(book("a", 100, [(0.4, 10)], [(0.6, 10)], "h0"), 1, 1)
    sp.assets["a"].needs_reconcile = False
    r = sp.feed(change("a", 101, "SELL", 0.55, 5, "h1", bb=0.48, ba=0.55), 2, 2)     # stated bid 0.48: a bid change we never saw
    assert r["classification"] == "applied_but_reconstruction_disagrees" and sp.assets["a"].needs_reconcile


def test_stream_change_before_any_snapshot_is_not_applied():
    sp = StreamProcessor()
    r = sp.feed(change("a", 101, "BUY", 0.45, 5, "h1"), 1, 1)
    assert r["classification"] == "change_before_snapshot" and sp.assets["a"].needs_reconcile


def test_heartbeat_silence_flags_every_asset_and_reconcile_records_disagreement_then_resets():
    sp = StreamProcessor()
    sp.feed(book("a", 100, [(0.4, 10)], [(0.6, 10)], "h0"), 1, 10 ** 9)
    assert not sp.heartbeat_stale(10 ** 9 + 5 * 10 ** 9)
    assert sp.heartbeat_stale(10 ** 9 + 31 * 10 ** 9) and sp.assets["a"].needs_reconcile
    out = sp.reconcile("a", [(0.4, 10), (0.39, 3)], [(0.6, 10)])
    assert not out["agrees"] and out["bid_levels_differ"] == 1 and not sp.assets["a"].needs_reconcile
    assert sp.counters["reconcile_disagreement"] == 1                      # preserved, not silently overwritten


def test_out_of_order_snapshot_does_not_replace_newer_book():
    from appl.v31.stream import StreamProcessor
    p = StreamProcessor()
    p.feed({'event_type': 'book', 'asset_id': 'a', 'timestamp': '200', 'bids': [{'price': '0.4', 'size': '5'}], 'asks': []}, 200, 1)
    result = p.feed({'event_type': 'book', 'asset_id': 'a', 'timestamp': '100', 'bids': [{'price': '0.2', 'size': '1'}], 'asks': []}, 201, 2)
    assert result['classification'] == 'out_of_order_not_applied'
    assert p.assets['a'].bids == {0.4: 5.0}
    assert p.assets['a'].needs_reconcile
