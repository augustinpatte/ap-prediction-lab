"""The ONLY HTTP client in the project. It can only read.

Guarantees, enforced in code and covered by tests:
  * GET is the only method. There is no method that sends anything else.
  * Only an explicit allowlist of (host, path pattern) can be requested.
  * No credentials are accepted: no auth headers, no cookies, no API keys.
  * Redirects are not followed.
  * A 403 or 451 is treated as a refusal and is never retried or routed around.
"""
from __future__ import annotations

import re
import time
from urllib.parse import urlsplit

import httpx

ALLOWED: dict[str, tuple[str, ...]] = {
    "gamma-api.polymarket.com": (r"/markets", r"/markets/keyset", r"/events", r"/events/keyset"),
    "data-api.polymarket.com": (r"/v2/trades",),
    "clob.polymarket.com": (r"/prices-history", r"/book", r"/time"),
}


class ForbiddenRequest(RuntimeError):
    pass


class AccessRefused(RuntimeError):
    """The remote side (or a network policy) refused access. Do not work around it."""


def assert_allowed(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme != "https":
        raise ForbiddenRequest(f"only https is allowed: {url}")
    if parts.username or parts.password:
        raise ForbiddenRequest("credentials in URLs are forbidden")
    patterns = ALLOWED.get(parts.hostname or "")
    if parts.port not in (None, 443) or patterns is None:
        raise ForbiddenRequest(f"host not on the read-only allowlist: {parts.netloc}")
    if not any(re.fullmatch(p, parts.path) for p in patterns):
        raise ForbiddenRequest(f"path not on the read-only allowlist: {parts.path}")


class ReadOnlyClient:
    def __init__(self, requests_per_second: float = 5.0, transport: httpx.BaseTransport | None = None,
                 max_retries: int = 4, max_download_bytes: int = 5_000_000_000):
        self._client = httpx.Client(
            transport=transport, timeout=30.0, follow_redirects=False,
            headers={"User-Agent": "appl-research/0.1 (read-only)"},
        )
        self._min_interval = 1.0 / requests_per_second
        self._last = 0.0
        self.max_retries = max_retries
        self.max_download_bytes = max_download_bytes
        self.bytes_downloaded = 0
        self.requests_made = 0

    def get_json(self, url: str, params: dict | None = None):
        assert_allowed(url)
        error: Exception | None = None
        attempts = self.max_retries + 1  # one request plus up to max_retries retries
        for attempt in range(attempts):
            wait = self._min_interval - (time.monotonic() - self._last)
            if wait > 0:
                time.sleep(wait)
            self._last = time.monotonic()
            try:
                r = self._client.get(url, params=params)
            except httpx.ProxyError as exc:
                raise AccessRefused(f"network policy refused {url}: {exc}") from exc
            except httpx.TransportError as exc:
                error = exc
                if attempt + 1 < attempts:
                    time.sleep(min(2 ** attempt, 20))
                continue
            self.requests_made += 1
            if r.status_code in (401, 403, 451):
                raise AccessRefused(f"HTTP {r.status_code} for {url}. Not retried, not bypassed.")
            if r.status_code == 429 or r.status_code >= 500:
                error = RuntimeError(f"HTTP {r.status_code}")
                if attempt + 1 < attempts:
                    time.sleep(min(2 ** attempt, 20))
                continue
            r.raise_for_status()
            self.bytes_downloaded += len(r.content)
            if self.bytes_downloaded > self.max_download_bytes:
                raise RuntimeError("download budget exceeded")
            return r.json()
        raise RuntimeError(f"GET {url} failed after {attempts} attempts: {error}")

    def close(self) -> None:
        self._client.close()
