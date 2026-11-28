import gzip
import json

import httpx

from appl.collectors import book_poller as B
from appl.ingestion.http import ReadOnlyClient


def raw_book(bids, asks, ts="1795821096790", h="h1"):
    return {"market": "0xm", "asset_id": "t1", "timestamp": ts, "hash": h, "tick_size": "0.01", "min_order_size": "5",
            "bids": [{"price": str(p), "size": str(s)} for p, s in bids],
            "asks": [{"price": str(p), "size": str(s)} for p, s in asks], "neg_risk": False, "last_trade_price": "0.5"}


def test_best_prices_never_depend_on_list_order():
    # live service order: bids ASCENDING, asks DESCENDING (best last). Documentation says the opposite.
    live = B.parse_book(raw_book([(0.01, 5), (0.40, 100), (0.45, 50)], [(0.99, 9), (0.60, 30), (0.50, 20)]))
    doc = B.parse_book(raw_book([(0.45, 50), (0.40, 100), (0.01, 5)], [(0.50, 20), (0.60, 30), (0.99, 9)]))
    assert live["best_bid"] == doc["best_bid"] == 0.45 and live["best_ask"] == doc["best_ask"] == 0.50
    assert live["bids"] == doc["bids"] and live["asks"] == doc["asks"]
    assert live["ask_depth_1c"] == 20 and abs(live["ask_depth_2c"] - 20) < 1e-9 and live["bid_depth_5c"] == 150


def test_empty_side_and_crossed_book_are_flagged_not_hidden():
    b = B.parse_book(raw_book([], [(0.5, 10)]))
    assert b["best_bid"] is None and b["best_ask"] == 0.5 and not b["crossed"]
    assert B.parse_book(raw_book([(0.6, 1)], [(0.5, 1)]))["crossed"]


def test_band_assignment_and_deterministic_rank():
    assert B.band_of(0.0) == 0 and B.band_of(0.5) == 2 and B.band_of(0.98) == 5 and B.band_of(0.99) is None
    assert B.rank(1, "x") == B.rank(1, "x") != B.rank(2, "x")


def make_collector(tmp_path, responses):
    calls = iter(responses)

    def handler(req):
        if req.url.path == "/time":
            return httpx.Response(200, json=1795821099)
        item = next(calls)
        return item if isinstance(item, httpx.Response) else httpx.Response(200, json=item)
    client = ReadOnlyClient(1000, transport=httpx.MockTransport(handler))
    (tmp_path / "a" / "b").mkdir(parents=True)
    return B.Collector(client, tmp_path / "a" / "b" / "d", interval_s=0.01)


def read(seg):
    return [json.loads(x) for x in gzip.open(seg, "rt").read().splitlines()]


def test_unchanged_hash_is_deduplicated_and_gaps_are_flagged(tmp_path):
    c = make_collector(tmp_path, [raw_book([(0.4, 1)], [(0.5, 1)], h="a"), raw_book([(0.4, 1)], [(0.5, 1)], h="a"),
                                  raw_book([(0.41, 1)], [(0.5, 1)], h="b")])
    tok = {"token": "t1", "condition_id": "0xm", "band": 2, "fee_type": "x", "end_date": None}
    r1 = c.record(tok, raw_book([(0.4, 1)], [(0.5, 1)], h="a"), 1000, 1100)
    r2 = c.record(tok, raw_book([(0.4, 1)], [(0.5, 1)], h="a"), 1000, 1200)
    assert "bids" in r1 and r2.get("unchanged") and "bids" not in r2
    r3 = c.record(tok, raw_book([(0.41, 1)], [(0.5, 1)], h="b"), 1000, 5_000_000)
    assert r3["gap_flag"] and "bids" in r3


def test_run_writes_heartbeats_clock_and_counts_errors_without_stopping(tmp_path):
    c = make_collector(tmp_path, [raw_book([(0.4, 1)], [(0.5, 1)], h="a"), httpx.Response(404, json={"error": "No orderbook exists"}),
                                  raw_book([(0.4, 1)], [(0.5, 1)], h="a")] * 3)
    toks = [{"token": "t1", "condition_id": "0xm", "band": 2, "fee_type": "x", "end_date": None},
            {"token": "t2", "condition_id": "0xn", "band": 2, "fee_type": "x", "end_date": None}]
    res = c.run(toks, minutes=0.02, label="t", progress=lambda *_: None)
    rows = read(res["segment"])
    kinds = [r["kind"] for r in rows]
    assert kinds[0] == "run_start" and kinds[-1] == "run_end" and "heartbeat" in kinds
    assert rows[0]["clock"]["resolution_ms"] == 1000 and "offset_ms_est" in rows[0]["clock"]
    assert c.stats["errors"] >= 1 and c.stats["polls"] >= 1


def test_refusal_stops_the_collector_and_is_never_retried(tmp_path):
    c = make_collector(tmp_path, [httpx.Response(451)])
    res = c.run([{"token": "t1", "condition_id": "0xm", "band": 2, "fee_type": "x", "end_date": None}], 0.05, "r", lambda *_: None)
    assert c.stats["refused"] == 1 and c.stop
    assert any(r["kind"] == "refused" for r in read(res["segment"]))


def test_collector_records_bytes_in_the_ledger_next_to_its_data_directory_not_in_the_repo_root(tmp_path):
    """Regression: the ledger path was built with parents[1], which for data/prospective is the repository root."""
    c = make_collector(tmp_path, [raw_book([(0.4, 1)], [(0.5, 1)])] * 5)
    c.out = tmp_path / "data" / "prospective"
    c.ledger_path = c.out.parent / "download_ledger.json"
    c.out.mkdir(parents=True, exist_ok=True)
    res = c.run([{"token": "t1", "condition_id": "0xm", "band": 2, "fee_type": "x", "end_date": None}], 0.02, "led", lambda *_: None)
    assert (tmp_path / "data" / "download_ledger.json").exists() and not (tmp_path / "download_ledger.json").exists()
