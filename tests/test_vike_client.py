"""The archive key may leave the process only for the fixed Vike host, in one header."""
import httpx
import pytest

from appl.ingestion.http import (ALLOWED, KEYED_HOSTS, ForbiddenRequest, MissingApiKey, ReadOnlyClient,
                                 assert_allowed)

KEY = 'vk_test_secret_value'


@pytest.fixture(autouse=True)
def _key(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)          # no .env here: only the environment variable counts
    monkeypatch.setenv('VIKE_API_KEY', KEY)


def _client(handler, **kw):
    return ReadOnlyClient(1000, transport=httpx.MockTransport(handler), max_retries=0, **kw)


def test_key_is_sent_to_vike_only_and_in_the_one_header():
    seen = []
    def handler(request):
        seen.append(request)
        return httpx.Response(200, json={'ok': 1})
    c = _client(handler)
    c.get_json('https://data.vike.io/v1/polymarket/archive/datasets', {'stream': 'l1_quotes'})
    c.get_json('https://clob.polymarket.com/time')
    assert seen[0].headers['x-api-key'] == KEY and KEY not in str(seen[0].url)
    assert 'x-api-key' not in seen[1].headers
    assert set(KEYED_HOSTS) == {'data.vike.io'}


def test_missing_key_sends_nothing(monkeypatch):
    monkeypatch.delenv('VIKE_API_KEY')
    calls = []
    c = _client(lambda r: calls.append(r) or httpx.Response(200, json={}))
    with pytest.raises(MissingApiKey):
        c.get_json('https://data.vike.io/v1/polymarket/archive/datasets')
    assert not calls


def test_key_never_appears_in_refusal_messages():
    c = _client(lambda r: httpx.Response(403))
    with pytest.raises(Exception) as info:
        c.get_json('https://data.vike.io/v1/polymarket/archive/url', {'date': '2026-11-28'})
    assert KEY not in str(info.value) and KEY not in repr(info.value)


@pytest.mark.parametrize('url', ['https://data.vike.io/v1/polymarket/orders', 'https://data.vike.io/v1/account',
                                 'http://data.vike.io/archive/manifest.json', 'https://data.vike.io.evil.example/archive/manifest.json'])
def test_only_listed_vike_paths_are_reachable(url):
    with pytest.raises(ForbiddenRequest):
        assert_allowed(url)


def test_no_vike_route_mentions_trading():
    # The one name containing "order" is the recorded book snapshot route; it is listed exactly, so /orders stays refused above.
    routes = [p for p in ALLOWED['data.vike.io'] if p != r'/v1/polymarket/orderbook']
    assert not any(word in p for p in routes for word in ('order', 'trade', 'wallet', 'account'))


def test_book_routes_are_exact():
    for path in ('orderbook', 'events', 'market_stats'):
        assert_allowed(f'https://data.vike.io/v1/polymarket/{path}')
    for path in ('orderbook/place', 'orderbooks', 'events/1', 'stream-events', 'smart_money', 'markets/0x' + 'a' * 64 + '/trades'):
        with pytest.raises(ForbiddenRequest):
            assert_allowed(f'https://data.vike.io/v1/polymarket/{path}')


def test_signed_download_requires_a_grant_and_meters_bytes(tmp_path):
    payload = b'x' * 5000
    c = _client(lambda r: httpx.Response(200, content=payload))
    url = 'https://files.example-cdn.com/day.parquet?sig=abc'
    with pytest.raises(ForbiddenRequest):
        c.download_file(url, tmp_path / 'a.parquet', max_bytes=10_000)
    c.grant_signed_download(url)
    out = c.download_file(url, tmp_path / 'a.parquet', max_bytes=10_000)
    assert out['bytes'] == 5000 and (tmp_path / 'a.parquet').read_bytes() == payload
    assert c.bytes_downloaded == 5000


def test_signed_download_stops_at_the_byte_limit_and_leaves_no_partial_file(tmp_path):
    c = _client(lambda r: httpx.Response(200, content=b'x' * 50_000))
    url = 'https://files.example-cdn.com/big.parquet?sig=abc'
    c.grant_signed_download(url)
    with pytest.raises(RuntimeError, match='byte limit'):
        c.download_file(url, tmp_path / 'b.parquet', max_bytes=1000)
    assert not list(tmp_path.glob('b.parquet*'))


@pytest.mark.parametrize('url', ['http://files.example-cdn.com/a', 'https://127.0.0.1/a', 'https://localhost/a',
                                 'https://u:p@files.example-cdn.com/a', 'https://files.example-cdn.com:8443/a',
                                 'https://clob.polymarket.com/book'])
def test_unacceptable_signed_hosts_are_refused(url):
    c = _client(lambda r: httpx.Response(200))
    with pytest.raises(ForbiddenRequest):
        c.grant_signed_download(url)


def test_range_header_is_sent_and_key_is_not(tmp_path):
    seen = []
    c = _client(lambda r: seen.append(r) or httpx.Response(206, content=b'abc'))
    url = 'https://files.example-cdn.com/day.parquet?sig=abc'
    c.grant_signed_download(url)
    c.download_file(url, tmp_path / 'r', max_bytes=100, byte_range=(10, 12))
    assert seen[0].headers['range'] == 'bytes=10-12' and 'x-api-key' not in seen[0].headers
