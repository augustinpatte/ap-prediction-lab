"""Pure validation helpers prepared for a possible Hugging Face source. NOT used for downloads: since 2026-12-06 ingestion/http.py allows huggingface.co for
METADATA endpoints only (repository info and file tree of the five registered datasets, redirects never followed, no `resolve/` path).
Nothing is downloaded, and any file use would be blocked by the protected-holdout guard when coverage overlaps 2026-10-01..2026-11-15.

Rules prepared (to be enabled only after the owner decides, the upstream terms are confirmed and coverage outside the protected window
is demonstrated): https only, no credentials in the URL, the dataset repository host exactly `huggingface.co`, download redirects only to
Hugging Face storage domains, every hop validated, and an API credential is never forwarded to any host other than `huggingface.co`.
"""
from __future__ import annotations

from urllib.parse import urlsplit

DATASET = 'trentmkelly/polymarket_historical_data'
REPO_HOST = 'huggingface.co'
STORAGE_SUFFIXES = ('.hf.co', '.huggingface.co')       # ASSUMPTION: Xet/LFS storage hosts end in these; verify on the first real redirect


def host_of(url: str) -> str:
    p = urlsplit(url)
    if p.scheme != 'https':
        raise ValueError('only https is allowed')
    if p.username or p.password:
        raise ValueError('credentials in URLs are forbidden')
    if not p.hostname:
        raise ValueError('no host')
    return p.hostname.lower()


def is_repo_url(url: str) -> bool:
    return host_of(url) == REPO_HOST and urlsplit(url).path.startswith(f'/datasets/{DATASET}/') or \
        (host_of(url) == REPO_HOST and urlsplit(url).path.startswith(f'/api/datasets/{DATASET}'))


def is_storage_host(url: str) -> bool:
    h = host_of(url)
    return h == REPO_HOST or any(h.endswith(s) for s in STORAGE_SUFFIXES)


def validate_chain(urls: list[str]) -> bool:
    """The first URL must be in the dataset repository; every redirect target must be a Hugging Face storage host."""
    if not urls or not is_repo_url(urls[0]):
        raise PermissionError('the request does not start in the dataset repository')
    for u in urls[1:]:
        if not is_storage_host(u):
            raise PermissionError(f'redirect to a host outside Hugging Face storage refused: {host_of(u)}')
    return True


def headers_for(url: str, headers: dict) -> dict:
    """Authorization is forwarded only to huggingface.co itself, never to a redirect target."""
    out = dict(headers)
    if host_of(url) != REPO_HOST:
        out.pop('Authorization', None)
        out.pop('authorization', None)
    return out
