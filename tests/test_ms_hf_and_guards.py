import pytest

from appl.multi_strategy import hf_guard as H


def test_dataset_repo_urls_are_recognised_and_other_hosts_are_not():
    assert H.is_repo_url('https://huggingface.co/datasets/trentmkelly/polymarket_historical_data/resolve/main/README.md?download=true')
    assert not H.is_repo_url('https://huggingface.co/datasets/someone/else/resolve/main/x')
    assert not H.is_repo_url('https://evil.example.com/datasets/trentmkelly/polymarket_historical_data/x')


def test_every_redirect_hop_is_validated():
    start = 'https://huggingface.co/datasets/trentmkelly/polymarket_historical_data/resolve/main/a.parquet'
    assert H.validate_chain([start, 'https://cas-bridge.xethub.hf.co/x'])
    with pytest.raises(PermissionError):
        H.validate_chain([start, 'https://cas-bridge.xethub.hf.co/x', 'https://example.org/steal'])
    with pytest.raises(PermissionError):
        H.validate_chain(['https://example.org/a'])


def test_http_and_credentials_are_refused_and_tokens_are_never_forwarded_to_storage_hosts():
    with pytest.raises(ValueError):
        H.host_of('http://huggingface.co/x')
    with pytest.raises(ValueError):
        H.host_of('https://user:pw@huggingface.co/x')
    assert 'Authorization' in H.headers_for('https://huggingface.co/api/x', {'Authorization': 'Bearer t'})
    assert 'Authorization' not in H.headers_for('https://cas-bridge.xethub.hf.co/x', {'Authorization': 'Bearer t'})


def test_huggingface_is_allowlisted_for_metadata_only():
    """Owner decision 2026-12-06 supersedes the earlier 'not expanded' rule: metadata endpoints of the five registered datasets only."""
    import pytest
    from appl.ingestion import http as HTTP
    ok = ['https://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data',
          'https://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data/tree/main',
          'https://huggingface.co/api/datasets/SII-WANGZJ/Polymarket_data/tree/main/data/sub-folder']
    for url in ok:
        HTTP.assert_allowed(url)
    refused = ['https://huggingface.co/datasets/trentmkelly/polymarket_historical_data/resolve/main/a.parquet',     # file content
               'https://huggingface.co/api/datasets/someone/else',                                                  # unregistered dataset
               'https://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data/tree/main/../x',         # path escape
               'https://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data/resolve/main/a',
               'https://cas-bridge.xethub.hf.co/x', 'https://hf.co/api/datasets/trentmkelly/polymarket_historical_data',
               'http://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data']
    for url in refused:
        with pytest.raises(HTTP.ForbiddenRequest):
            HTTP.assert_allowed(url)
    assert 'huggingface.co' not in HTTP.KEYED_HOSTS             # never sent a credential


def test_a_huggingface_redirect_is_an_error_and_is_never_followed():
    import httpx
    import pytest
    from appl.ingestion import http as HTTP
    seen = []
    def handler(request):
        seen.append(str(request.url))
        return httpx.Response(307, headers={'location': 'https://cas-bridge.xethub.hf.co/blob'})
    client = HTTP.ReadOnlyClient(requests_per_second=1000, transport=httpx.MockTransport(handler), max_retries=0)
    with pytest.raises(HTTP.HTTPStatusError):
        client.get_json('https://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data')
    assert seen == ['https://huggingface.co/api/datasets/trentmkelly/polymarket_historical_data']
