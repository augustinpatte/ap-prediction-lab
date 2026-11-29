"""Regression tests for the problems found when the adapter first met the live service (2026-11-27):
a silent ten-minute listing, outcome_index = 999, and no way to resume or see progress.
All against a FAKE server. The real service is never contacted from tests."""
import gzip
from pathlib import Path
import json

import httpx
import pytest

from appl.ingestion import polymarket as api
from appl.ingestion.http import ReadOnlyClient
from appl.ingestion.progress import ProgressMeter
from appl.ingestion.storage import BudgetExceeded
from appl.normalization import polymarket as pm
from test_api_paper_safety import FakeServer, market, trades_for


def mk_client(handler):
    return ReadOnlyClient(100_000, transport=httpx.MockTransport(handler), max_retries=1)


def quiet(*_):
    pass


# ---- outcome mapping: token id is the only authority ------------------------------------------------

def test_outcome_index_999_and_wrong_indexes_never_decide_the_outcome():
    base = {"proxy_wallet": "0xa", "side": "BUY", "size": 10, "price": 0.30, "timestamp": 1_000}
    trades = [
        {**base, "token_id": "T1", "outcome_index": 999, "transaction_hash": "h1"},   # the live anomaly
        {**base, "token_id": "T1", "outcome_index": 0, "transaction_hash": "h2"},     # contradicts the token
        {**base, "token_id": "T1", "outcome_index": 1, "transaction_hash": "h3"},     # consistent
        {**base, "token_id": "UNKNOWN", "outcome_index": 0, "transaction_hash": "h4"},
    ]
    orders, stats = pm.normalize_trades("c", ["T0", "T1"], trades)
    assert stats["unmappable_outcome"] == 1
    assert stats["outcome_index_unreliable"] == 1 and stats["outcome_index_disagrees_with_token"] == 1
    # T1 is the second outcome: a BUY at 0.30 is a SELL of the first outcome at 0.70 in every case
    assert len(orders) == 3
    assert all(o[3] == -1 and abs(o[6] - 0.70) < 1e-9 for o in orders)


# ---- trades: server-side filter is verified, not assumed --------------------------------------------

def test_trades_for_other_conditions_are_dropped_and_counted():
    rows = trades_for(1)[:5] + trades_for(2)[:3]

    def handler(request):
        return httpx.Response(200, json={"data": rows, "pagination": {"has_more": False}})
    stats = {}
    got, truncated = api.fetch_trades(mk_client(handler), "0x0001", 1000, stats)
    assert len(got) == 5 and stats["condition_mismatch"] == 3 and not truncated


def test_has_more_false_ends_pagination_even_with_a_cursor():
    calls = []

    def handler(request):
        calls.append(1)
        return httpx.Response(200, json={"data": trades_for(1)[:2],
                                         "pagination": {"has_more": False, "next_cursor": "zzz"}})
    api.fetch_trades(mk_client(handler), "0x0001", 1000)
    assert len(calls) == 1


def test_repeated_trade_cursor_stops():
    def handler(request):
        return httpx.Response(200, json={"data": trades_for(1)[:2], "pagination": {"next_cursor": "same"}})
    with pytest.raises(RuntimeError, match="cursor repeated"):
        api.fetch_trades(mk_client(handler), "0x0001", 10**9)


# ---- listing safeguards ------------------------------------------------------------------------------

def test_listing_stops_on_repeated_cursor_and_page_cap():
    def loop(request):
        return httpx.Response(200, json={"markets": [market(1)], "next_cursor": "same"})
    with pytest.raises(RuntimeError, match="cursor repeated"):
        api.list_closed_markets(mk_client(loop), "a", "b")

    n = []

    def endless(request):
        n.append(1)
        return httpx.Response(200, json={"markets": [market(1)], "next_cursor": f"c{len(n)}"})
    with pytest.raises(RuntimeError, match="max_pages"):
        api.list_closed_markets(mk_client(endless), "a", "b", max_pages=5)
    assert len(n) == 5


def test_markets_outside_the_window_are_excluded_even_if_the_server_ignores_the_filter(tmp_cfg):
    def handler(request):
        if request.url.path == "/markets/keyset":
            inside, outside = market(1), market(2) | {"endDate": "2030-01-01T00:00:00Z"}
            return httpx.Response(200, json={"markets": [inside, outside]})
        return httpx.Response(200, json={"data": trades_for(1)[:3], "pagination": {}})
    raw = api.ingest(tmp_cfg, "research", client=mk_client(handler), progress=quiet)
    sample = json.loads((raw / "markets.json").read_text())
    assert [m["conditionId"] for m in sample] == ["0x0001"]
    survey = json.loads((raw / "listing_survey.json").read_text())
    assert survey["out_of_window"] == 1 and survey["rows"] == 2


def test_stored_sample_drops_bulky_and_outcome_correlated_fields():
    slim = api.slim_market(market(3) | {"description": "x" * 5000, "image": "u", "volumeNum": 9e6,
                                        "events": [{"id": "1", "title": "T", "markets": [{"big": 1}]}]})
    assert "description" not in slim and "image" not in slim and "volumeNum" not in slim
    assert slim["events"] == [{"id": "1", "title": "T"}]
    assert slim["conditionId"] == "0x0003" and "clobTokenIds" in slim


# ---- streaming listing keeps a bounded sample and equals the in-memory hash sample -------------------

def test_streaming_sample_matches_hash_sample_and_is_bounded(tmp_cfg):
    tmp_cfg.sources["polymarket_public"]["research"]["max_markets"] = 12
    server = FakeServer(n_markets=57)
    raw = api.ingest(tmp_cfg, "research", client=mk_client(server), progress=quiet)
    got = [m["conditionId"] for m in json.loads((raw / "markets.json").read_text())]
    everything = [market(i) for i in range(57)]
    want = [m["conditionId"] for m in api.hash_sample(everything, 12, tmp_cfg.seed)]
    assert got == want and len(got) == 12


# ---- resumability --------------------------------------------------------------------------------------

class Dying:
    """Serves a FakeServer but fails after `limit` listing pages, like a lost connection or Ctrl-C."""

    def __init__(self, server, limit):
        self.server, self.limit, self.pages = server, limit, 0

    def __call__(self, request):
        if request.url.path == "/markets/keyset":
            self.pages += 1
            if self.pages > self.limit:
                raise httpx.ConnectError("simulated disconnect")
        return self.server(request)


def test_interrupted_listing_resumes_from_its_cursor_without_refetching_pages(tmp_cfg, monkeypatch):
    monkeypatch.setattr(api, "SAVE_EVERY_PAGES", 1)
    with pytest.raises(RuntimeError):
        api.ingest(tmp_cfg, "research", client=mk_client(Dying(FakeServer(n_markets=57), limit=3)), progress=quiet)
    raw = tmp_cfg.path("data", "raw", "polymarket")
    state = json.loads((raw / "listing_state.json").read_text())
    assert state["pages"] == 3 and state["cursor"] and not state.get("complete")
    fresh = FakeServer(n_markets=57)
    api.ingest(tmp_cfg, "research", client=mk_client(fresh), progress=quiet)
    assert sum(p == "/markets/keyset" for _, _, p in fresh.log) == 3   # pages 4, 5, 6 only (10 per page)
    got = [m["conditionId"] for m in json.loads((raw / "markets.json").read_text())]
    want = [m["conditionId"] for m in api.hash_sample([market(i) for i in range(57)], 1500, tmp_cfg.seed)]
    assert got == want


def test_listing_state_with_other_parameters_is_refused(tmp_cfg):
    raw = tmp_cfg.path("data", "raw", "polymarket")
    raw.mkdir(parents=True)
    (raw / "listing_state.json").write_text(json.dumps({"params": {"seed": -1}, "cursor": "x", "pages": 1,
                                                        "sample": {}, "survey": {}}))
    with pytest.raises(RuntimeError, match="different parameters"):
        api.ingest(tmp_cfg, "research", client=mk_client(FakeServer()), progress=quiet)


def test_trade_files_are_atomic_and_an_interrupted_market_is_not_marked_done(tmp_cfg):
    server = FakeServer(n_markets=5)

    def handler(request):
        if request.url.path == "/v2/trades" and request.url.params["condition"] == "0x0003":
            raise httpx.ConnectError("simulated disconnect")
        return server(request)
    with pytest.raises(RuntimeError):
        api.ingest(tmp_cfg, "research", client=mk_client(handler), progress=quiet)
    raw = tmp_cfg.path("data", "raw", "polymarket")
    ck = json.loads((raw / "checkpoint.json").read_text()) if (raw / "checkpoint.json").exists() else {}
    assert "0x0003" not in ck and not (raw / "trades" / "0x0003.jsonl.gz").exists()
    assert not list((raw / "trades").glob("*.tmp"))
    for name in ck:   # every file the checkpoint calls done is a complete, readable gzip
        assert len(gzip.open(raw / "trades" / f"{name}.jsonl.gz", "rt").read().splitlines()) == ck[name]["rows"]
    api.ingest(tmp_cfg, "research", client=mk_client(server), progress=quiet)
    assert len(json.loads((raw / "checkpoint.json").read_text())) == 5


# ---- visibility, counters and budgets -------------------------------------------------------------------

def test_progress_lines_show_requests_megabytes_disk_and_eta(tmp_cfg):
    lines = []
    api.ingest(tmp_cfg, "research", client=mk_client(FakeServer(n_markets=25)), progress=lines.append,
               meter_every_s=0)
    text = "\n".join(lines)
    assert "listing: page" in text and "trades: market" in text and "done:" in text
    assert "requests" in text and "MB downloaded" in text and "% of 5 GB" in text and "eta" in text


def test_meter_is_rate_limited():
    t = [0.0]
    out = []
    c = mk_client(lambda r: httpx.Response(200, json={}))
    m = ProgressMeter(out.append, c, Path("/nonexistent"), 5.0, every_s=5.0, clock=lambda: t[0])
    for _ in range(10):
        m.tick("x")
    assert len(out) == 1
    t[0] = 6.0
    m.tick("x")
    assert len(out) == 2


def test_runtime_budget_stops_cleanly_and_a_rerun_finishes(tmp_cfg):
    server = FakeServer(n_markets=25)
    now = [0.0]

    def clock():
        now[0] += 60.0       # every check costs a simulated minute
        return now[0]
    with pytest.raises(api.RuntimeBudgetExceeded, match="run the same command"):
        api.ingest(tmp_cfg, "research", client=mk_client(server), progress=quiet, clock=clock)
    api.ingest(tmp_cfg, "research", client=mk_client(FakeServer(n_markets=25)), progress=quiet)
    raw = tmp_cfg.path("data", "raw", "polymarket")
    assert len(json.loads((raw / "checkpoint.json").read_text())) == 25


def test_projected_storage_over_budget_stops_before_filling_the_disk(tmp_cfg):
    tmp_cfg.budgets.max_storage_gb = 0.00005      # 50 kB: too small for 25 markets of trades
    with pytest.raises(BudgetExceeded):
        api.ingest(tmp_cfg, "research", client=mk_client(FakeServer(n_markets=25)), progress=quiet)


def test_client_counts_requests_by_host_and_retries():
    state = {"n": 0}

    def handler(request):
        state["n"] += 1
        return httpx.Response(429 if state["n"] == 1 else 200, headers={"retry-after": "0"}, json={"ok": 1})
    import appl.ingestion.http as h
    sleeps = []
    orig, h.time.sleep = h.time.sleep, sleeps.append
    try:
        c = mk_client(handler)
        c.get_json("https://clob.polymarket.com/time")
    finally:
        h.time.sleep = orig
    st = c.stats()
    assert st["requests"] == 2 and st["retries"] == 1 and st["by_host"] == {"clob.polymarket.com": 2}
    assert st["bytes_downloaded"] > 0


# ---- download budget is cumulative across runs -------------------------------------------------------------

def test_download_ledger_accumulates_across_runs_and_blocks_when_used_up(tmp_cfg):
    from appl.ingestion.storage import DownloadLedger
    path = tmp_cfg.path("data", "download_ledger.json")
    api.ingest(tmp_cfg, "research", client=mk_client(FakeServer(n_markets=5)), progress=quiet)
    first = DownloadLedger(path).total()
    assert first > 0
    DownloadLedger(path).add("earlier run", int(5e9) - first - 10)       # leaves 10 bytes
    other = tmp_cfg.path("data", "raw", "polymarket")
    for f in list(other.glob("*.json")):
        f.unlink()
    with pytest.raises(Exception):                                         # download budget exceeded mid-run
        api.ingest(tmp_cfg, "research", client=mk_client(FakeServer(n_markets=5)), progress=quiet)
    assert DownloadLedger(path).total() >= 5e9 - 10                        # the failed run was recorded too
    DownloadLedger(path).add("another", int(1e9))
    with pytest.raises(BudgetExceeded, match="used up"):
        api.ingest(tmp_cfg, "research", client=mk_client(FakeServer(n_markets=5)), progress=quiet)


def test_download_ledger_keeps_entries_from_overlapping_instances(tmp_cfg):
    from appl.ingestion.storage import DownloadLedger
    path = tmp_cfg.path('data', 'download_ledger.json')
    first, second = DownloadLedger(path), DownloadLedger(path)
    first.add('one', 4)
    second.add('two', 7)
    assert DownloadLedger(path).total() == 11
    assert first.remaining(1) == 1_000_000_000 - 11


def test_streamed_oversize_and_error_bodies_count_against_budget():
    c = ReadOnlyClient(100000, transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b'x' * 40000)),
        max_retries=0, max_download_bytes=20000)
    with pytest.raises(RuntimeError, match='download budget exceeded'):
        c.get_json('https://clob.polymarket.com/time')
    assert 20000 < c.bytes_downloaded <= 20000 + 16384
    c.close()
    c = ReadOnlyClient(100000, transport=httpx.MockTransport(
        lambda request: httpx.Response(403, content=b'denied')),
        max_retries=0, max_download_bytes=100)
    from appl.ingestion.http import AccessRefused
    with pytest.raises(AccessRefused):
        c.get_json('https://clob.polymarket.com/time')
    assert c.bytes_downloaded == len(b'denied')
    c.close()


def test_response_body_limit_is_independent_of_run_budget():
    c = ReadOnlyClient(100000, transport=httpx.MockTransport(
        lambda request: httpx.Response(200, content=b'x' * 50000)),
        max_retries=0, max_download_bytes=1000000, max_response_bytes=20000)
    with pytest.raises(RuntimeError, match='response body limit exceeded'):
        c.get_json('https://clob.polymarket.com/time')
    assert c.bytes_downloaded == 32768
    c.close()


def test_download_reservation_is_atomic_conservative_and_reconciled(tmp_cfg):
    from appl.ingestion.storage import DownloadLedger, BudgetExceeded
    path=tmp_cfg.path('data','reservations.json')
    a,b=DownloadLedger(path),DownloadLedger(path)
    token=a.reserve('first',80,.0000001)
    with pytest.raises(BudgetExceeded): b.reserve('second',21,.0000001)
    assert b.remaining(.0000001)==20
    a.finalize_reservation(token,30)
    a.finalize_reservation(token,30)
    assert b.remaining(.0000001)==70
    assert len(json.loads(path.read_text())['entries'])==2


def test_concurrent_download_reservations_do_not_oversubscribe(tmp_cfg):
    from concurrent.futures import ThreadPoolExecutor
    from appl.ingestion.storage import DownloadLedger, BudgetExceeded
    path=tmp_cfg.path('data','concurrent-reservations.json')
    def reserve(_):
        try: return DownloadLedger(path).reserve('run',80,.0000001)
        except BudgetExceeded: return None
    with ThreadPoolExecutor(max_workers=2) as pool: results=list(pool.map(reserve,range(2)))
    assert sum(x is not None for x in results)==1
    assert DownloadLedger(path).total()==80


def test_interrupted_transport_has_conservative_byte_reserve():
    def fail(request): raise httpx.ReadTimeout('interrupted')
    c=ReadOnlyClient(100000,transport=httpx.MockTransport(fail),max_retries=0,max_download_bytes=100000)
    with pytest.raises(RuntimeError): c.get_json('https://clob.polymarket.com/time')
    assert c.stats()['interrupted_reserve_bytes']==16384
    assert c.bytes_downloaded==16384
    c.close()


def test_process_death_leaves_download_reservation_counted(tmp_cfg):
    import subprocess,sys
    from appl.ingestion.storage import DownloadLedger
    path=tmp_cfg.path('data','crashed-reservation.json')
    code='''import os,sys
from pathlib import Path
from appl.ingestion.storage import DownloadLedger
DownloadLedger(Path(sys.argv[1])).reserve('interrupted run',80,.0000001)
os._exit(42)
'''
    assert subprocess.run([sys.executable,'-c',code,str(path)],check=False).returncode==42
    assert DownloadLedger(path).remaining(.0000001)==20


def test_two_bounded_response_bodies_run_concurrently_and_share_budget():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    barrier=threading.Barrier(2)
    def handler(request):
        barrier.wait(timeout=3)
        return httpx.Response(200,json={'ok':True})
    client=ReadOnlyClient(100000,transport=httpx.MockTransport(handler),max_retries=0,
                          max_download_bytes=1000,max_concurrent_bodies=2)
    with ThreadPoolExecutor(max_workers=2) as pool:
        responses=list(pool.map(lambda _:client.get_json('https://clob.polymarket.com/time'),range(2)))
    assert responses==[{'ok':True},{'ok':True}]
    assert client.requests_made==2 and 0<client.bytes_downloaded<1000
    client.close()


def test_concurrent_body_budget_excess_is_bounded_by_inflight_chunks():
    import threading
    from concurrent.futures import ThreadPoolExecutor
    barrier=threading.Barrier(2)
    def handler(request):
        barrier.wait(timeout=3)
        return httpx.Response(200,content=b'x'*40000)
    client=ReadOnlyClient(100000,transport=httpx.MockTransport(handler),max_retries=0,
                          max_download_bytes=20000,max_concurrent_bodies=2)
    def request(_):
        try: client.get_json('https://clob.polymarket.com/time')
        except RuntimeError as exc: return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:
        errors=list(pool.map(request,range(2)))
    assert all('download budget exceeded' in error for error in errors)
    assert 20000<client.bytes_downloaded<=20000+2*16384
    client.close()
