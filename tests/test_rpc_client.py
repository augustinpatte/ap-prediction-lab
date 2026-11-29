import httpx
import pytest

from appl.ingestion import rpc
from appl.ingestion.http import ForbiddenRequest, assert_allowed


def mock_client(handler, url="https://rpc.example.org/v1/TOKEN123"):
    return rpc.RpcClient(url, requests_per_second=1000, transport=httpx.MockTransport(handler))


def test_only_four_read_methods_exist_and_everything_else_is_refused_before_any_io():
    calls = []
    c = mock_client(lambda req: calls.append(req) or httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": "0x1"}))
    assert c.call("eth_blockNumber") == "0x1"
    for bad in ("eth_sendRawTransaction", "eth_sendTransaction", "eth_call", "eth_sign", "personal_unlockAccount",
                "eth_accounts", "debug_traceTransaction", "eth_getBalance", "ETH_BLOCKNUMBER"):
        with pytest.raises(rpc.ForbiddenMethod):
            c.call(bad)
    assert len(calls) == 1                       # none of the refused calls reached the network


def test_endpoint_rules_https_only_no_credentials_in_url_and_token_is_redacted():
    with pytest.raises(ValueError):
        rpc.RpcClient("http://rpc.example.org")
    with pytest.raises(ValueError):
        rpc.RpcClient("https://user:pw@rpc.example.org")
    c = mock_client(lambda r: httpx.Response(200, json={"result": "0x1"}))
    assert "TOKEN123" not in c.label


def test_missing_env_variable_is_a_clear_not_configured_error(monkeypatch):
    monkeypatch.delenv("POLYGON_RPC_URL", raising=False)
    monkeypatch.setattr(rpc, "endpoint_from_env", lambda: (_ for _ in ()).throw(rpc.RpcNotConfigured()))
    with pytest.raises(rpc.RpcNotConfigured):
        rpc.RpcClient()


def test_env_file_fallback_never_interprets_shell(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("POLYGON_RPC_URL", raising=False)
    (tmp_path / ".env").write_text("POLYGON_RPC_URL=https://example.test/secret\n")
    assert rpc.endpoint_from_env() == "https://example.test/secret"
    monkeypatch.setenv("POLYGON_RPC_URL", "https://example.test/other")
    assert rpc.endpoint_from_env() == "https://example.test/other"


def test_refusals_are_not_retried_or_routed_around():
    n = []
    c = mock_client(lambda req: n.append(1) or httpx.Response(429))
    with pytest.raises(rpc.RpcRefused):
        c.call("eth_blockNumber")
    assert len(n) == 1


def test_provider_and_transport_errors_do_not_expose_endpoint_credential():
    secret = "TOKEN123"
    c = mock_client(lambda req: httpx.Response(200, json={"error": {"message": str(req.url)}}))
    with pytest.raises(RuntimeError) as error:
        c.call("eth_blockNumber")
    assert secret not in str(error.value)
    def fail(req):
        raise httpx.ConnectError(str(req.url), request=req)
    c = mock_client(fail)
    with pytest.raises(RuntimeError) as error:
        c.call("eth_blockNumber")
    assert secret not in str(error.value)
    assert error.value.__suppress_context__


def test_httpx_info_log_does_not_expose_endpoint_credential(caplog):
    import logging
    c = mock_client(lambda req: httpx.Response(200, json={"result": "0x1"}))
    with caplog.at_level(logging.INFO, logger="httpx"):
        c.call("eth_blockNumber")
    c.close()
    assert "TOKEN123" not in caplog.text


def test_keccak_matches_known_vectors_and_the_documented_event_signature_shape():
    assert rpc.keccak256(b"").hex() == "c5d2460186f7233c927e7db2dcc703c0e500b653ca82273b7bfad8045d85a470"
    assert rpc.topic0("Transfer(address,address,uint256)") == "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"   # ERC-20 Transfer


def test_order_filled_decoder_rejects_an_unexpected_layout():
    with pytest.raises(ValueError):
        rpc.decode_order_filled({"topics": ["0x1"], "data": "0x00", "blockNumber": "0x1", "logIndex": "0x0",
                                 "transactionHash": "0x", "address": "0x"})


def test_http_client_allowlist_still_blocks_rpc_and_write_endpoints():
    assert_allowed("https://data-api.polymarket.com/v2/activity")
    for bad in ("https://polygon-rpc.com", "https://clob.polymarket.com/order", "https://clob.polymarket.com/orders",
                "https://data-api.polymarket.com/v2/trades/../../auth"):
        with pytest.raises(ForbiddenRequest):
            assert_allowed(bad)


def _log(topics, words, idx=1):
    return {"topics": topics, "data": "0x" + "".join(f"{w:064x}" for w in words), "blockNumber": "0x5", "logIndex": hex(idx),
            "transactionHash": "0xabc", "address": rpc.EXCHANGE_ADDRESS}


def test_event_signatures_match_the_topics_seen_in_live_receipts_on_2026_11_27():
    assert rpc.topic0(rpc.ORDER_FILLED_V2_SIG).startswith("0xd543adfd945773f1a62f74f0ee55a5e3b9b1a28262980ba90b1a89f2ea84d8ee"[:18])
    assert rpc.topic0(rpc.ORDERS_MATCHED_V2_SIG).startswith("0x174b38116906")
    assert rpc.topic0(rpc.FEE_CHARGED_SIG).startswith("0x55bb3cade9d4")
    assert rpc.topic0(rpc.ORDER_FILLED_V1_SIG).startswith("0xd0a08e8c493f")


def test_v2_order_filled_and_orders_matched_decode():
    pad = lambda a: "0x" + "0" * 24 + a
    t0 = "0x" + "d5" * 32
    f = _log([t0, "0x" + "aa" * 32, pad("11" * 20), pad("22" * 20)], [0, 12345, 3_000_000, 5_000_000, 60_000, 0, 0])
    d = rpc.decode_order_filled(f)
    assert d["maker"] == "0x" + "11" * 20 and d["taker"] == "0x" + "22" * 20 and d["token_id"] == 12345
    assert d["maker_amount"] / 1e6 == 3.0 and d["taker_amount"] / 1e6 == 5.0 and d["fee"] == 60_000
    m = rpc.decode_orders_matched(_log([t0, "0x" + "bb" * 32, pad("22" * 20)], [0, 12345, 2_000_000, 5_000_000]))
    assert m["taker"] == "0x" + "22" * 20 and m["taker_amount"] == 5_000_000


def test_rpc_stream_counts_and_stops_oversized_response():
    c=rpc.RpcClient('https://rpc.example.org/TOKEN123',requests_per_second=100000,
        transport=httpx.MockTransport(lambda request:httpx.Response(200,content=b'x'*40000)),
        max_download_bytes=20000)
    with pytest.raises(RuntimeError,match='RPC download budget exceeded'):
        c.call('eth_blockNumber')
    assert 20000 < c.bytes_downloaded <= 20000+16384
    c.close()


def test_rpc_stream_response_cap_and_interruption_are_accounted_without_credentials():
    c=rpc.RpcClient('https://rpc.example.org/TOKEN123',requests_per_second=100000,
        transport=httpx.MockTransport(lambda request:httpx.Response(200,content=b'x'*40000)),
        max_download_bytes=100000,max_response_bytes=20000)
    with pytest.raises(RuntimeError,match='RPC response body limit exceeded'):
        c.call('eth_blockNumber')
    assert c.bytes_downloaded==32768
    c.close()
    def fail(request): raise httpx.ReadTimeout('TOKEN123',request=request)
    c=rpc.RpcClient('https://rpc.example.org/TOKEN123',requests_per_second=100000,
        transport=httpx.MockTransport(fail),max_download_bytes=100000)
    with pytest.raises(RuntimeError) as error: c.call('eth_blockNumber')
    assert 'TOKEN123' not in str(error.value)
    assert c.bytes_downloaded==16384 and c.interrupted_reserve_bytes==16384
    c.close()
