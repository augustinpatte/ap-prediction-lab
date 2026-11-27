"""Dataset A ingestion against a FAKE server (the real service is never contacted from tests)."""
import gzip
import json

import httpx
import pytest

from appl.ingestion import priceset
from appl.ingestion.http import ForbiddenRequest, ReadOnlyClient
from appl.ingestion.progress import ProgressMeter


def ev(i, end="2026-03-05T12:00:00Z", n=3, tags=("crypto",)):
    return {"id": str(i), "slug": f"e{i}", "title": f"E{i}", "endDate": end, "closed": True, "negRisk": False,
            "tags": [{"slug": t} for t in tags],
            "markets": [{"conditionId": f"0x{i:02d}{j:02d}", "question": "q", "outcomes": '["Yes", "No"]',
                         "outcomePrices": '["1", "0"]', "clobTokenIds": f'["T{i}_{j}", "U{i}_{j}"]',
                         "endDate": end, "closed": True, "closedTime": "2026-03-05 11:00:00+00"} for j in range(n)]}


class Fake:
    def __init__(self, events):
        self.events = events
        self.calls = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(str(req.url))
        assert req.method == "GET"
        q = dict(req.url.params)
        if req.url.path == "/events/keyset":
            lo, hi = q["end_date_min"], q["end_date_max"]
            rows = [e for e in self.events if any(t["slug"] == q["tag_slug"] for t in e["tags"])
                    and lo[:10] <= e["endDate"][:10] < hi[:10]]
            return httpx.Response(200, json={"events": rows[:int(q["limit"])], "next_cursor": None})
        if req.url.path == "/prices-history":
            if q.get("startTs") and int(q["endTs"]) - int(q["startTs"]) > 15 * 86400:
                return httpx.Response(400, json={"error": "bad window"})
            return httpx.Response(200, json={"history": [{"t": 1000 + k * 60, "p": 0.5} for k in range(5)]})
        return httpx.Response(404)


def mk(fake):
    return ReadOnlyClient(100_000, transport=httpx.MockTransport(fake), max_retries=0)


def small_cfg(tmp_cfg):
    import yaml
    p2 = tmp_cfg.prereg_v2
    p2["sampling_A"]["window_scheduled_end"] = ["2026-03-04", "2026-03-06"]
    p2["sampling_A"]["listing_tags_and_K"] = {"crypto": 2, "sports": 1}
    return tmp_cfg


def test_listing_takes_first_k_per_slice_splits_and_writes_protected_apart(tmp_cfg):
    cfg = small_cfg(tmp_cfg)
    cfg.prereg_v2["splits_A"]["final"] = ["2026-03-06", "2026-03-06"]
    cfg.prereg_v2["splits_A"]["validation"] = ["2026-03-05", "2026-03-05"]
    cfg.prereg_v2["splits_A"]["development"] = ["2026-03-04", "2026-03-04"]
    events = [ev(1, "2026-03-04T10:00:00Z"), ev(2, "2026-03-04T11:00:00Z"), ev(3, "2026-03-04T12:00:00Z"),
              ev(4, "2026-03-05T10:00:00Z"), ev(5, "2026-03-06T10:00:00Z", tags=("crypto", "sports"))]
    fake = Fake(events)
    client = mk(fake)
    meter = ProgressMeter(lambda *_: None, client, cfg.path("data"), 5.0)
    import time
    stats = priceset.run_listing(cfg, client, meter, time.monotonic() + 100)
    research = [json.loads(x) for x in (cfg.path("data", "raw", "priceset") / "events.jsonl").read_text().splitlines()]
    protected = [json.loads(x) for x in (cfg.path("data", "protected", "priceset") / "events.jsonl").read_text().splitlines()]
    assert [e["id"] for e in research] == ["1", "2", "4"]          # K=2 on day 03-04: first two only
    assert [e["id"] for e in protected] == ["5"]                    # final period lives under protected/
    assert all(e["split"] != "final" for e in research)
    assert protected[0]["category"] == "sports"                     # category rule: sports before crypto
    assert stats["events_duplicate"] == 1                           # event 5 listed under two tags
    # resume: nothing is requested again
    n = len(fake.calls)
    priceset.run_listing(cfg, client, meter, time.monotonic() + 100)
    assert len(fake.calls) == n


def test_history_daily_for_all_fine_for_calibration_subset_and_resume(tmp_cfg):
    cfg = small_cfg(tmp_cfg)
    cfg.prereg_v2["splits_A"]["development"] = ["2026-03-01", "2026-03-31"]
    cfg.prereg_v2["sampling_A"]["calibration_subset_per_event"] = 1
    fake = Fake([ev(1, "2026-03-04T10:00:00Z", n=3)])
    client = mk(fake)
    meter = ProgressMeter(lambda *_: None, client, cfg.path("data"), 5.0)
    import time
    priceset.run_listing(cfg, client, meter, time.monotonic() + 100)
    fake.calls.clear()
    stats = priceset.run_history(cfg, client, meter, time.monotonic() + 100, 10**9)
    assert stats["fetched"] == 3 and stats["errors"] == 0
    assert sum("fidelity=1440" in c for c in fake.calls) == 3
    assert sum("fidelity=60" in c for c in fake.calls) == 1 and sum("fidelity=5&" in c or c.endswith("fidelity=5") for c in fake.calls) == 1
    files = list((cfg.path("data", "raw", "priceset") / "series").glob("*.json.gz"))
    assert len(files) == 3
    docs = [json.loads(gzip.open(f, "rt").read()) for f in files]
    assert sum("hourly" in d for d in docs) == 1
    n = len(fake.calls)
    priceset.run_history(cfg, client, meter, time.monotonic() + 100, 10**9)
    assert len(fake.calls) == n                                      # resumed: nothing refetched


def test_history_window_error_is_recorded_not_worked_around(tmp_cfg):
    cfg = small_cfg(tmp_cfg)
    cfg.prereg_v2["splits_A"]["development"] = ["2026-03-01", "2026-03-31"]
    e = ev(1, "2026-03-04T10:00:00Z", n=1)
    fake = Fake([e])
    client = mk(fake)
    meter = ProgressMeter(lambda *_: None, client, cfg.path("data"), 5.0)
    import time
    priceset.run_listing(cfg, client, meter, time.monotonic() + 100)
    r = priceset.fetch_series(client, "T", {"startTs": 0, "endTs": 40 * 86400, "fidelity": 60})
    assert r == {"error": 400, "pts": []}


def test_history_byte_budget_stops_before_overspending(tmp_cfg):
    cfg = small_cfg(tmp_cfg)
    cfg.prereg_v2["splits_A"]["development"] = ["2026-03-01", "2026-03-31"]
    fake = Fake([ev(1, "2026-03-04T10:00:00Z", n=5)])
    client = mk(fake)
    meter = ProgressMeter(lambda *_: None, client, cfg.path("data"), 5.0)
    import time
    priceset.run_listing(cfg, client, meter, time.monotonic() + 100)
    from appl.ingestion.storage import BudgetExceeded
    with pytest.raises(BudgetExceeded):
        priceset.run_history(cfg, client, meter, time.monotonic() + 100, 1)


def test_post_is_still_impossible_for_batch_history():
    with pytest.raises(ForbiddenRequest):
        ReadOnlyClient(1).get_json("https://clob.polymarket.com/batch-prices-history")


def test_first_token_keeps_named_outcome_markets_and_flags_yes_no_labels():
    assert priceset._first_token({"outcomes": '["Yes", "No"]', "clobTokenIds": '["a", "b"]'}) == ("a", True)
    assert priceset._first_token({"outcomes": '["Lakers", "Celtics"]', "clobTokenIds": '["a", "b"]'}) == ("a", False)
    assert priceset._first_token({"outcomes": '["No", "Yes"]', "clobTokenIds": '["a", "b"]'}) == ("a", False)
    assert priceset._first_token({"outcomes": '["A", "B", "C"]', "clobTokenIds": '["a", "b", "c"]'}) == (None, False)


def test_client_counters_and_pacing_are_exact_across_threads():
    import time as _t
    from concurrent.futures import ThreadPoolExecutor
    def handler(req):
        return httpx.Response(200, json={"history": []})
    c = ReadOnlyClient(200.0, transport=httpx.MockTransport(handler), max_retries=0)
    t0 = _t.monotonic()
    with ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda i: c.get_json("https://clob.polymarket.com/prices-history", {"market": str(i)}), range(100)))
    el = _t.monotonic() - t0
    assert c.requests_made == 100 and c.by_host["clob.polymarket.com"] == 100
    assert c.bytes_downloaded == 100 * len(b'{"history":[]}')
    assert el >= 0.45          # 100 requests at 200 per second cannot finish faster than the shared pace allows
