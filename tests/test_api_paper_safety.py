"""Official-API adapter against a FAKE server (never the real service), paper trading, and the
guarantees that no real order can be placed."""
import ast
import json

import httpx
import pytest
import yaml

from appl.execution_simulation.fills import ExecParams
from appl.ingestion import polymarket as api
from appl.ingestion.http import ALLOWED, AccessRefused, ForbiddenRequest, ReadOnlyClient, assert_allowed
from appl.normalization import polymarket as pm
from appl.paper_trading import observer
from appl.paper_trading.executor import ExecutionInterface, SimulatedExecutor
from appl.paper_trading.ledger import Ledger, LedgerCorrupt
from appl.validation import dataset, runner
from appl.config import Config

from conftest import REPO


def market(i, closed=True, winner=0):
    return {"conditionId": f"0x{i:04x}", "clobTokenIds": json.dumps([f"Y{i}", f"N{i}"]),
            "outcomes": json.dumps(["Yes", "No"]), "closed": closed,
            "outcomePrices": json.dumps(["1", "0"] if winner == 0 else ["0", "1"]),
            "closedTime": f"2026-0{1 + i % 8}-{1 + i % 27:02d} 12:00:00+00",
            "endDate": f"2026-0{1 + i % 8}-{1 + i % 27:02d}T11:00:00Z", "umaResolutionStatus": "resolved",
            "events": [{"id": str(i), "title": f"Event {i}"}], "question": f"Q{i}", "tags": [{"slug": "politics"}]}


def trades_for(i, n=130):
    start = int(pm.parse_time_ms(market(i)["closedTime"]) / 1000) - 90_000
    out = []
    for k in range(n):
        price = round(0.30 + 0.4 * ((k * 7919 + i) % 101) / 101, 3)
        out.append({"proxy_wallet": f"0xw{(k + i) % 9}", "side": "BUY" if (k + i) % 3 else "SELL",
                    "token_id": f"Y{i}", "condition_id": f"0x{i:04x}", "size": 10 + (k * 37) % 500,
                    "price": price, "timestamp": start + k * 300, "outcome": "Yes", "outcome_index": 0,
                    "transaction_hash": f"0x{i}-{k}", "name": "SHOULD NOT BE STORED", "bio": "x"})
    out[-1]["price"] = 0.97 if i % 2 == 0 else 0.03  # a decisive last print that matches the winner
    return out


class FakeServer:
    def __init__(self, n_markets=30):
        self.n = n_markets
        self.log = []

    def __call__(self, request):
        self.log.append((request.method, request.url.host, request.url.path))
        q = dict(request.url.params)
        if request.url.path == "/markets/keyset":
            start = int(q.get("after_cursor", 0))
            page = [market(i, winner=i % 2) for i in range(start, min(start + 10, self.n))]
            body = {"markets": page}
            if start + 10 < self.n:
                body["next_cursor"] = str(start + 10)
            return httpx.Response(200, json=body)
        if request.url.path == "/v2/trades":
            i = int(q["condition"], 16)
            all_rows = trades_for(i)
            offset = int(q.get("cursor", 0))
            body = {"data": all_rows[offset:offset + 50], "pagination": {}}
            if offset + 50 < len(all_rows):
                body["pagination"]["next_cursor"] = str(offset + 50)
            return httpx.Response(200, json=body)
        return httpx.Response(404)


def client(server):
    return ReadOnlyClient(100_000, transport=httpx.MockTransport(server), max_retries=1)


def test_adapter_paginates_resumes_drops_profile_fields_and_feeds_wallet_strategies(tmp_cfg):
    server = FakeServer()
    raw = api.ingest(tmp_cfg, "research", client=client(server), progress=lambda *_: None)
    assert {m for m, _, _ in server.log} == {"GET"}
    ck = json.loads((raw / "checkpoint.json").read_text())
    assert len(ck) == 30 and all(v["rows"] == 130 and not v["truncated"] for v in ck.values())
    import gzip
    first = gzip.open(next((raw / "trades").glob("*.gz")), "rt").readline()
    assert "SHOULD NOT BE STORED" not in first and "bio" not in first
    before = len(server.log)
    api.ingest(tmp_cfg, "research", client=client(server), progress=lambda *_: None)
    assert len(server.log) == before                        # fully resumable: nothing refetched

    out = tmp_cfg.path("data", "processed", "polymarket")
    stats = pm.normalize(raw, out, progress=lambda *_: None)
    assert stats["markets"] == 30 and stats["exact_duplicates"] == 0
    ds = dataset.build(tmp_cfg, "polymarket", progress=lambda *_: None)
    assert ds.wallets and ds.store is None
    assert ds.classification.startswith("PRELIMINARY_SIGNAL_STUDY")
    assert {"w_skill", "w_rel_size"} <= set(ds.features.columns)
    camp = runner.Campaign(tmp_cfg, ds, progress=lambda *_: None)
    rules = camp.rule_experiments()
    by_family = {}
    for e in rules:
        by_family.setdefault(e["family"], []).append(e["executed"])
    assert all(by_family["S06"]) and not any(by_family["S17"])   # wallets run, book rules do not


def test_hash_sample_ignores_outcomes_and_volume():
    a = [market(i, winner=0) | {"volume": i} for i in range(50)]
    b = [market(i, winner=1) | {"volume": 50 - i} for i in range(50)]
    assert [m["conditionId"] for m in api.hash_sample(a, 10, 1)] == \
        [m["conditionId"] for m in api.hash_sample(b, 10, 1)]


def test_changed_schema_stops_ingestion():
    c = ReadOnlyClient(100_000, transport=httpx.MockTransport(lambda r: httpx.Response(200, json={"x": []})))
    with pytest.raises(ValueError, match="schema"):
        api.list_closed_markets(c, "a", "b")


@pytest.mark.parametrize("url", [
    "https://clob.polymarket.com/order", "https://clob.polymarket.com/orders",
    "https://clob.polymarket.com/auth/api-key", "http://clob.polymarket.com/book",
    "https://clob.polymarket.com.evil.example/book", "https://user:pw@clob.polymarket.com/book",
    "https://clob.polymarket.com:8443/book", "https://api.polymarket.us/v1/orders"])
def test_forbidden_urls(url):
    with pytest.raises(ForbiddenRequest):
        assert_allowed(url)


def test_refusals_are_not_retried():
    calls = []
    c = ReadOnlyClient(100_000, transport=httpx.MockTransport(lambda r: calls.append(1) or httpx.Response(451)))
    with pytest.raises(AccessRefused):
        c.get_json("https://clob.polymarket.com/book")
    assert len(calls) == 1


def test_source_code_contains_no_way_to_send_writes_or_sign():
    """Static check over the package: no HTTP write verbs, no wallet or signing libraries."""
    banned_modules = {"web3", "eth_account", "py_clob_client", "ccxt", "requests", "aiohttp", "websockets",
                      "socket", "smtplib"}
    banned_calls = {"post", "put", "patch", "delete"}
    rpc_post_streams = 0
    for path in (REPO / "src" / "appl").rglob("*.py"):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""]
                forbidden = {n.split(".")[0] for n in names} & banned_modules
                if path == REPO / "src/appl/ingestion/ws.py":
                    forbidden -= {"websockets"}  # owner-authorized public market transport only
                assert not forbidden, f"{path}: {names}"
                if any(n.split(".")[0] == "httpx" for n in names):
                    # owner decision 2026-11-27: http.py (GET) and the read-only JSON-RPC client rpc.py only
                    assert path.name in ("http.py", "rpc.py"), f"only ingestion/http.py and rpc.py may import httpx: {path}"
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                assert node.func.attr not in banned_calls, f"{path}:{node.lineno} calls .{node.func.attr}()"
                if node.func.attr == 'stream':
                    assert node.args and isinstance(node.args[0],ast.Constant), f'{path}: stream method must be literal'
                    method=node.args[0].value
                    if method == 'GET':
                        assert path == REPO / 'src/appl/ingestion/http.py'
                    else:
                        assert path == REPO / 'src/appl/ingestion/rpc.py' and method == 'POST'
                        rpc_post_streams += 1
    assert rpc_post_streams == 1, "rpc.py must contain exactly one read-only JSON-RPC POST stream"
    from appl.ingestion.rpc import ALLOWED_METHODS
    assert ALLOWED_METHODS == {"eth_blockNumber", "eth_getLogs", "eth_getBlockByNumber", "eth_getTransactionReceipt"}
    for forbidden in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_sign", "eth_call", "personal_"):
        assert forbidden not in "".join(ALLOWED_METHODS)
    # owner decision 2026-12-07: one exact exception, Vike's recorded book snapshot (GET, data only). It places nothing.
    read_only_books = {("data.vike.io", r"/v1/polymarket/orderbook")}
    assert not any("order" in p for host, patterns in ALLOWED.items() for p in patterns if (host, p) not in read_only_books)


def test_configuration_cannot_enable_real_execution(tmp_path, tmp_cfg):
    path = tmp_cfg.path("config", "execution.yaml")
    data = yaml.safe_load(path.read_text())
    for bad in ({"mode": "live"}, {"private_key": "x"}):
        path.write_text(yaml.safe_dump({**data, **bad}))
        with pytest.raises(Exception):
            Config(tmp_cfg.root)
    with pytest.raises(ValueError):
        SimulatedExecutor(ExecParams(), mode="live")


def test_only_one_executor_exists_and_it_is_simulated():
    assert [c.__name__ for c in ExecutionInterface.__subclasses__()] == ["SimulatedExecutor"]


def decision(**kw):
    return {"decision_ms": 1000, "direction": 1, "limit_price": 0.60, "fee_rate": 0.05, **kw}


def test_simulated_executor():
    ex = SimulatedExecutor(ExecParams(latency_seconds=1))
    book = {"t_ms": 2000, "bids": [(0.50, 100)], "asks": [(0.52, 20), (0.58, 100), (0.65, 100)]}
    r = ex.execute(decision(), book)
    assert r["simulated"] and r["status"] == "filled" and r["price"] <= 0.58 and r["fee"] > 0
    assert ex.execute(decision(limit_price=0.51), book)["reason"] == "price_beyond_limit"
    assert ex.execute(decision(), {**book, "t_ms": 999_999})["reason"] == "no_book_in_time"
    with pytest.raises(AssertionError):
        ex.execute(decision(), {**book, "t_ms": 1500})


def test_ledger_detects_edits_and_deletions(tmp_path):
    path = tmp_path / "l.jsonl"
    ledger = Ledger(path)
    for i in range(3):
        ledger.append("decision", {"i": i})
    assert len(Ledger(path).verify()) == 3
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[1].replace('"i": 1', '"i": 9'), lines[2]]) + "\n")
    with pytest.raises(LedgerCorrupt):
        Ledger(path)
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    with pytest.raises(LedgerCorrupt):
        Ledger(path)


def test_live_observation_runs_in_foreground_against_fake_server_and_stops(tmp_cfg):
    now = [1_000_000.0]
    calls = []

    def handler(request):
        calls.append(request.method)
        p = request.url.path
        if p == "/markets/keyset":
            return httpx.Response(200, json={"markets": [market(1, closed=False)]})
        if p == "/book":
            return httpx.Response(200, json={"bids": [{"price": "0.49", "size": "500"}],
                                             "asks": [{"price": "0.51", "size": "500"}]})
        if p == "/v2/trades":
            return httpx.Response(200, json={"data": [], "pagination": {}})
        return httpx.Response(404)

    ledger = tmp_cfg.path("data", "paper", "live.jsonl")
    out = observer.live(tmp_cfg, ledger, minutes=1, n_markets=1, poll_seconds=20,
                        client=ReadOnlyClient(100_000, transport=httpx.MockTransport(handler)),
                        clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s),
                        progress=lambda *_: None)
    assert out["errors"] == 0 and set(calls) == {"GET"}
    kinds = [e["body"]["kind"] for e in Ledger(ledger).verify()]
    assert kinds[0] == "session_start" and kinds[-1] == "session_end"


def test_command_line_full_path_on_trades_only_api_data(tmp_cfg):
    """Regression: validate-data crashed on data without order books, which is exactly what the
    official API returns. Runs the real commands on a FAKE server's data."""
    from types import SimpleNamespace

    from appl import __main__ as cli

    tmp_cfg.research["statistics"].update(bootstrap_resamples=100, permutations=200)
    (tmp_cfg.root / "docs").mkdir()
    raw = api.ingest(tmp_cfg, "research", client=client(FakeServer()), progress=lambda *_: None)
    out = tmp_cfg.path("data", "processed", "polymarket")
    pm.normalize(raw, out, progress=lambda *_: None)
    dataset.build_split_manifest(tmp_cfg, out, dataset.protected_dir(tmp_cfg, "polymarket"),
                                 dataset.manifest_path(tmp_cfg, "polymarket"))
    args = SimpleNamespace(dataset="polymarket")
    assert cli.cmd_validate_data(tmp_cfg, args) == 0
    assert cli.cmd_build_features(tmp_cfg, args) == 0
    assert cli.cmd_run_experiments(tmp_cfg, args) == 0
    assert cli.cmd_audit_results(tmp_cfg, args) == 0
    assert cli.cmd_generate_report(tmp_cfg, args) == 0
    result = json.loads(tmp_cfg.path("experiments", "results", "campaign_polymarket.json").read_text())
    names = [c["check"] for c in result["audit"]["checks"]]
    assert any("future is deleted" in n for n in names)          # leakage audit must not be skipped
    assert result["data_classification"].startswith("PRELIMINARY_SIGNAL_STUDY")
    assert not result["portfolio"]["available"]
    assert any("order books" in x for x in result["limitations"])
    assert not any("No wallet identifiers" in x for x in result["limitations"])
    report = tmp_cfg.path("reports", "executive_report_polymarket.md").read_text()
    assert "PRELIMINARY_SIGNAL_STUDY" in report and "no wallet data" not in report
    page = tmp_cfg.path("reports", "dashboard_polymarket.html").read_text()
    assert "Wallet analysis: NOT AVAILABLE" not in page
    assert not tmp_cfg.path("reports", "executive_report.md").exists()   # main report not overwritten


def test_geoblock_allowlist_is_limited_to_public_compliance_endpoint():
    from appl.ingestion.http import assert_allowed, ForbiddenRequest
    assert_allowed('https://polymarket.com/api/geoblock')
    with pytest.raises(ForbiddenRequest):
        assert_allowed('https://polymarket.com/api/orders')
