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


def test_the_http_allowlist_was_not_expanded_to_huggingface():
    from pathlib import Path
    text = Path('src/appl/ingestion/http.py').read_text()
    assert 'huggingface' not in text and 'hf.co' not in text
