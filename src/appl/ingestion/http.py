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
import threading
import time
from urllib.parse import urlsplit

import httpx

ALLOWED: dict[str, tuple[str, ...]] = {
    # Public compliance check only; it grants no trading or data-use permission.
    "polymarket.com": (r"/api/geoblock",),
    "gamma-api.polymarket.com": (r"/markets", r"/markets/keyset", r"/events", r"/events/keyset", r"/events/[0-9]+", r"/events/[0-9]+/tags"),
    # V3 additions (read-only GET endpoints documented at docs.polymarket.com, read 2026-11-27):
    # /v2/activity (wallet activity incl. split, merge, redeem, rewards), /v2/positions, /v2/status (data freshness)
    # V3.1: /v2/resolutions (resolution lifecycle: proposed, disputed, resolved_at), GET, used to measure how long after the market
    # close time a final outcome is actually known (chronological-integrity check).
    "data-api.polymarket.com": (r"/v2/trades", r"/v2/activity", r"/v2/positions", r"/v2/status", r"/v2/resolutions"),
    # V3.1 additions (GET quote endpoints documented at docs.polymarket.com/api-reference/market-data, read 2026-11-27),
    # used only to cross-check recorded books against other public quote sources: /midpoint, /spread, /price, /last-trade-price,
    # /tick-size. The POST batch variants (/books, /midpoints, ...) stay forbidden (GET only).
    "clob.polymarket.com": (r"/prices-history", r"/book", r"/time", r"/midpoint", r"/spread", r"/price", r"/last-trade-price",
                            r"/tick-size", r"/fee-rate", r"/clob-markets/0x[0-9a-fA-F]{64}"),
}


HTTPStatusError = httpx.HTTPStatusError   # re-exported so that no other module needs to import httpx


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
                 max_retries: int = 4, max_download_bytes: int = 5_000_000_000,
                 max_response_bytes: int = 32_000_000, max_concurrent_bodies: int = 1):
        if max_concurrent_bodies not in (1,2):
            raise ValueError('at most two concurrent response bodies are supported')
        # Explicit timeouts: a hung connection fails in seconds and is retried, never silent for minutes.
        self._client = httpx.Client(
            transport=transport, timeout=httpx.Timeout(30.0, connect=10.0), follow_redirects=False,
            headers={"User-Agent": "appl-research/0.1 (read-only)"},
        )
        self._min_interval = 1.0 / requests_per_second
        self._next_slot = 0.0           # global pacing across threads: one request slot every _min_interval
        self._lock = threading.Lock()
        # Shared counters are locked per chunk. At most two already in-flight
        # decoded chunks can exceed the limit; transport overhead is unmetered.
        self._body_lock = threading.BoundedSemaphore(max_concurrent_bodies)
        self.max_concurrent_bodies = max_concurrent_bodies
        self.max_retries = max_retries
        self.max_download_bytes = max_download_bytes
        self.max_response_bytes = max_response_bytes
        self.bytes_downloaded = 0
        self.interrupted_reserve_bytes = 0
        self.requests_made = 0          # responses received (any status)
        self.retries = 0                # attempts repeated after a timeout, 429 or 5xx
        self.by_host: dict[str, int] = {}

    def stats(self) -> dict:
        return {"requests": self.requests_made, "retries": self.retries,
                "bytes_downloaded": self.bytes_downloaded, "interrupted_reserve_bytes": self.interrupted_reserve_bytes, "by_host": dict(self.by_host)}

    def _backoff(self, attempt: int, retry_after: str | None = None) -> None:
        with self._lock:
            self.retries += 1
        delay = min(2 ** attempt, 20)
        if retry_after:
            try:  # honour the server's own request to slow down (never speed up, never bypass)
                delay = max(delay, min(float(retry_after), 60.0))
            except ValueError:
                pass
        time.sleep(delay)

    def get_json(self, url: str, params: dict | None = None):
        assert_allowed(url)
        error: Exception | None = None
        attempts = self.max_retries + 1  # one request plus up to max_retries retries
        for attempt in range(attempts):
            with self._lock:      # reserve the next free request slot; the pace is shared by all threads
                now = time.monotonic()
                slot = max(now, self._next_slot)
                self._next_slot = slot + self._min_interval
            if slot > now:
                time.sleep(slot - now)
            try:
                # A bounded number of in-flight bodies share one locked budget.
                # Decoded chunks, including error bodies, are metered.
                with self._body_lock:
                    with self._lock:
                        if self.bytes_downloaded >= self.max_download_bytes:
                            raise RuntimeError("download budget exceeded")
                    with self._client.stream("GET", url, params=params) as r:
                        host = urlsplit(url).hostname or ""
                        with self._lock:
                            self.requests_made += 1
                            self.by_host[host] = self.by_host.get(host, 0) + 1
                        body = bytearray()
                        for chunk in r.iter_bytes(chunk_size=16384):
                            with self._lock:
                                self.bytes_downloaded += len(chunk)
                                over = self.bytes_downloaded > self.max_download_bytes
                            if over:
                                raise RuntimeError("download budget exceeded")
                            if len(body) + len(chunk) > self.max_response_bytes:
                                raise RuntimeError("response body limit exceeded")
                            body.extend(chunk)
                        if r.status_code in (401, 403, 451):
                            raise AccessRefused(f"HTTP {r.status_code} for {url}. Not retried, not bypassed.")
                        if r.status_code == 429 or r.status_code >= 500:
                            error = RuntimeError(f"HTTP {r.status_code}")
                            retry_after = r.headers.get("retry-after")
                        else:
                            r.raise_for_status()
                            import json
                            return json.loads(body)
            except httpx.ProxyError as exc:
                with self._lock:
                    self.bytes_downloaded += 16384
                    self.interrupted_reserve_bytes += 16384
                raise AccessRefused(f"network policy refused {url}: {exc}") from exc
            except httpx.TransportError as exc:
                # A decoded partial chunk may be buffered when a stream fails.
                with self._lock:
                    self.bytes_downloaded += 16384
                    self.interrupted_reserve_bytes += 16384
                error = exc
                retry_after = None
            except KeyboardInterrupt:
                with self._lock:
                    self.bytes_downloaded += 16384
                    self.interrupted_reserve_bytes += 16384
                raise
            if attempt + 1 < attempts:
                self._backoff(attempt, retry_after)
        raise RuntimeError(f"GET {url} failed after {attempts} attempts: {error}")

    def close(self) -> None:
        self._client.close()
