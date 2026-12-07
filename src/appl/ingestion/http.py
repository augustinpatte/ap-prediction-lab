"""The ONLY HTTP client in the project. It can only read.

Guarantees, enforced in code and covered by tests:
  * GET is the only method. There is no method that sends anything else.
  * Only an explicit allowlist of (host, path pattern) can be requested.
  * No credentials are accepted from callers: no auth headers, no cookies, no API keys passed in.
    The single exception (owner decision 2026-12-01, read-only archive access) is KEYED_HOSTS: a fixed table of
    hosts whose read-only data key is read from the environment at request time, sent only to that host in one
    fixed header, and never placed in a URL, log line, exception or return value. Polymarket hosts never get a key.
  * Redirects are not followed.
  * A 403 or 451 is treated as a refusal and is never retried or routed around.
"""
from __future__ import annotations

import os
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
    # Vike archive provider (owner decision 2026-12-01). Read-only data endpoints documented at
    # https://vike.io/docs/endpoints/data/polymarket/archive-datasets/ (read 2026-11-30). A free-plan key is required
    # for everything except the manifest and samples. No order, trading or account route is listed here.
    "data.vike.io": (r"/archive/manifest\.json", r"/archive/samples/[A-Za-z0-9_.-]+",
                     r"/v1/polymarket/archive/datasets", r"/v1/polymarket/archive/url",
                     r"/v1/polymarket/markets", r"/v1/polymarket/markets/0x[0-9a-fA-F]{64}",
                     r"/v1/polymarket/settlements/0x[0-9a-fA-F]{64}",
                     # documented bulk route (outcome-bearing; used only after journals are frozen)
                     r"/v1/polymarket/settlements/bulk",
                     # Owner decision 2026-12-07, after Vike's reply that the free key covers non-Parquet REST data: the documented
                     # read-only book routes (https://vike.io/data/api). `orderbook` is a recorded snapshot, not an order route.
                     r"/v1/polymarket/orderbook", r"/v1/polymarket/events", r"/v1/polymarket/market_stats",
                     # The account's own quota counters (documented quota check, owner brief 2026-12-07). Read only.
                     r"/v1/account/usage"),
    # Weather research (owner brief 2026-12-07 section 9; assessment in reports/vike_expanded_research/). Archived forecasts as issued
    # (Open-Meteo previous runs, CC BY 4.0, non-commercial) and station observations (Iowa Environmental Mesonet, public domain).
    "previous-runs-api.open-meteo.com": (r"/v1/forecast",),
    "mesonet.agron.iastate.edu": (r"/cgi-bin/request/asos\.py",),
    # Hugging Face, METADATA ONLY (owner decision 2026-12-06). The five dataset repositories of the source register, the JSON
    # endpoints that describe them (repository info with licence card data, and the file tree with sizes). There is deliberately NO
    # `resolve/` path, so no file content can be requested; redirects are never followed (a 3xx is an error), so storage hosts are never
    # contacted; no credential is attached to this host. Any download needs a separate owner decision, size verification and the
    # holdout identity filter (see appl.multi_strategy.hf_guard).
    "huggingface.co": tuple(
        pattern for repo in (r"trentmkelly/polymarket_historical_data", r"SII-WANGZJ/Polymarket_data", r"TimeSeventeen/Polymarket-v1",
                             r"moose-code/polymarket-onchain-v1", r"marketlens/polymarket-resolved-markets")
        for pattern in (rf"/api/datasets/{repo}", rf"/api/datasets/{repo}/tree/main(?:/(?!\.\.?(?:/|$))[A-Za-z0-9_.\-]+)*")),
}

# host -> (header name, environment variable). The ONLY place a credential can come from.
KEYED_HOSTS: dict[str, tuple[str, str]] = {"data.vike.io": ("X-API-KEY", "VIKE_API_KEY")}


class MissingApiKey(RuntimeError):
    """A keyed host was requested but no key is configured. Nothing was sent."""


def _api_key(variable: str) -> str:
    value = os.environ.get(variable, "").strip()
    if not value:
        from pathlib import Path
        path = Path(".env")
        if path.is_file():
            for line in path.read_text().splitlines():
                key, sep, rest = line.partition("=")
                if sep and key.strip() == variable:
                    value = rest.strip().strip("\"'")
                    break
    if not value:
        raise MissingApiKey(f"{variable} is not set; see .env.example")
    return value


def _is_ip_literal(host: str) -> bool:
    import ipaddress
    try:
        ipaddress.ip_address(host.strip("[]"))
        return True
    except ValueError:
        return False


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
        self.last_quota: dict[str, str] = {}   # provider quota headers only (never request headers)
        self.last_notes: dict[str, str] = {}   # advisory response headers of the LAST response (x-vike-note, x-vike-hint)
        self._granted_downloads: set[str] = set()   # signed URLs returned by a keyed host, never guessed

    def _headers_for(self, url: str) -> dict:
        """The only way a credential can leave this process: host-scoped, from the environment."""
        entry = KEYED_HOSTS.get(urlsplit(url).hostname or "")
        if not entry:
            return {}
        return {entry[0]: _api_key(entry[1])}

    def grant_signed_download(self, url: str) -> None:
        """Record a download URL that a keyed archive API returned for this request.

        The URL itself is the credential (a time-limited signature), so it is never logged or stored.
        Only https URLs on a named host are accepted; IP literals, userinfo and non-default ports are refused.
        """
        parts = urlsplit(url)
        if parts.scheme != "https" or not parts.hostname or parts.username or parts.password \
                or parts.port not in (None, 443) or _is_ip_literal(parts.hostname) or parts.hostname == "localhost":
            raise ForbiddenRequest("signed download URL is not an acceptable https host")
        if parts.hostname in ALLOWED and parts.hostname not in KEYED_HOSTS:
            raise ForbiddenRequest("signed download URL may not point at an API host")
        self._granted_downloads.add(url)

    def download_file(self, url: str, dest, *, max_bytes: int, byte_range: tuple[int, int] | None = None) -> dict:
        """Stream a granted signed URL to disk, metering every decoded byte. GET only, no retry, no key sent.

        `byte_range` is an inclusive (first, last) HTTP Range request. Support is the server's to decline, in which
        case the full body would arrive; the byte limit then stops the transfer rather than exceed the budget.
        """
        from pathlib import Path
        if url not in self._granted_downloads:
            raise ForbiddenRequest("download URL was not granted by a keyed archive API response")
        if not isinstance(max_bytes, int) or max_bytes <= 0:
            raise ValueError("max_bytes must be a positive integer")
        headers = {"Accept-Encoding": "identity"}   # decoded bytes then equal transferred bytes
        if byte_range is not None:
            first, last = byte_range
            if not (0 <= first <= last):
                raise ValueError("invalid byte range")
            headers["Range"] = f"bytes={first}-{last}"
        dest = Path(dest)
        part = dest.with_name(dest.name + ".part")
        dest.parent.mkdir(parents=True, exist_ok=True)
        received = 0
        try:
            with self._body_lock:
                with self._client.stream("GET", url, headers=headers) as r:
                    with self._lock:
                        self.requests_made += 1
                        host = urlsplit(url).hostname or ""
                        self.by_host[host] = self.by_host.get(host, 0) + 1
                    if r.status_code in (401, 403, 451):
                        raise AccessRefused(f"HTTP {r.status_code} for a signed download. Not retried, not bypassed.")
                    if r.status_code not in (200, 206):
                        raise RuntimeError(f"signed download failed with HTTP {r.status_code}")
                    status, length = r.status_code, r.headers.get("content-length")
                    with part.open("wb") as handle:
                        for chunk in r.iter_bytes(chunk_size=1 << 20):
                            received += len(chunk)
                            with self._lock:
                                self.bytes_downloaded += len(chunk)
                                over = self.bytes_downloaded > self.max_download_bytes
                            if over or received > max_bytes:
                                raise RuntimeError("download byte limit reached; transfer stopped")
                            handle.write(chunk)
            part.replace(dest)
        except BaseException:
            part.unlink(missing_ok=True)
            raise
        return {"bytes": received, "status": status, "content_length": length}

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
        import json
        return json.loads(self._get_body(url, params))

    def get_text(self, url: str, params: dict | None = None) -> str:
        """The same GET, with the same guards and metering, for a CSV answer."""
        return self._get_body(url, params).decode('utf-8')

    def _get_body(self, url: str, params: dict | None = None) -> bytes:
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
                    with self._client.stream("GET", url, params=params, headers=self._headers_for(url)) as r:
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
                        quota = {k: v for k, v in r.headers.items() if k.lower().startswith(("x-vike-quota", "x-ratelimit"))}
                        if quota:
                            self.last_quota = quota
                        self.last_notes = {k: v for k, v in r.headers.items() if k.lower() in ("x-vike-note", "x-vike-hint", "retry-after")}
                        if r.status_code in (401, 403, 451):
                            raise AccessRefused(f"HTTP {r.status_code} for {url}. Not retried, not bypassed.")
                        if r.status_code == 429 or r.status_code >= 500:
                            error = RuntimeError(f"HTTP {r.status_code}")
                            retry_after = r.headers.get("retry-after")
                        else:
                            r.raise_for_status()
                            return bytes(body)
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
