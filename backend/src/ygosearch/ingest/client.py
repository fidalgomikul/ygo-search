"""YGOPRODeck API client: rate-limited, retrying, and only the calls we need.

API rules (https://ygoprodeck.com/api-guide/):
- 20 requests/second max, or you are blocked for 1 hour. We default to 5/s.
- Store data locally; don't query the API per user search.
- Download each image once and host it yourself; never hotlink.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from typing import Any

import httpx

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}


class YgoApiError(RuntimeError):
    pass


class RateLimiter:
    """Spaces calls at least 1/rate seconds apart (thread-safe)."""

    def __init__(self, per_second: float, clock=time.monotonic, sleep=time.sleep) -> None:
        if per_second <= 0:
            raise ValueError("per_second must be > 0")
        self.interval = 1.0 / per_second
        self._clock, self._sleep = clock, sleep
        self._next = 0.0
        self._lock = threading.Lock()

    def wait(self) -> None:
        with self._lock:
            now = self._clock()
            if now < self._next:
                self._sleep(self._next - now)
                now = self._next
            self._next = now + self.interval


@dataclass(frozen=True)
class DbVersion:
    database_version: str
    last_update: str


class YgoProDeckClient:
    def __init__(
        self,
        base_url: str,
        requests_per_second: float = 5.0,
        user_agent: str = "ygo-contextual-search",
        max_retries: int = 4,
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"User-Agent": user_agent, "Accept": "application/json"},
            # The full dump is tens of MB: allow a long read.
            timeout=httpx.Timeout(connect=10, read=180, write=30, pool=10),
            transport=transport,
            follow_redirects=True,
        )
        self._limiter = RateLimiter(requests_per_second, sleep=sleep)
        self._max_retries = max_retries
        self._sleep = sleep

    def __enter__(self) -> YgoProDeckClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._http.close()

    # -- low level ---------------------------------------------------------

    def get(self, url: str, params: dict[str, Any] | None = None) -> httpx.Response:
        """GET with rate limiting and exponential backoff on transient errors."""
        for attempt in range(self._max_retries + 1):
            self._limiter.wait()
            try:
                resp = self._http.get(url, params=params)
            except httpx.TransportError as exc:
                if attempt == self._max_retries:
                    raise YgoApiError(f"network error on {url}: {exc}") from exc
                log.warning("network error on %s (%s), retrying", url, exc)
            else:
                if resp.status_code not in RETRY_STATUSES:
                    if resp.status_code >= 400:
                        raise YgoApiError(f"{url} -> HTTP {resp.status_code}: {resp.text[:300]}")
                    return resp
                if attempt == self._max_retries:
                    raise YgoApiError(f"{url} -> HTTP {resp.status_code} after retries")
                log.warning("HTTP %s on %s, retrying", resp.status_code, url)
            self._sleep(min(2**attempt, 30))
        raise AssertionError("unreachable")

    # -- endpoints ---------------------------------------------------------

    def db_version(self) -> DbVersion:
        data = self.get("/checkDBVer.php").json()
        row = data[0] if isinstance(data, list) else data
        return DbVersion(str(row["database_version"]), str(row["last_update"]))

    def all_cards_raw(self) -> bytes:
        """The whole card database in one call, with misc info (formats, dates, ...)."""
        resp = self.get("/cardinfo.php", params={"misc": "yes"})
        payload = resp.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("data"), list):
            raise YgoApiError("unexpected cardinfo.php response shape")
        return resp.content


class ImageDownloader:
    """Downloads card images once, politely. Absolute URLs (images.ygoprodeck.com)."""

    def __init__(
        self,
        requests_per_second: float = 5.0,
        user_agent: str = "ygo-contextual-search",
        transport: httpx.BaseTransport | None = None,
        sleep=time.sleep,
    ) -> None:
        self._http = httpx.Client(
            headers={"User-Agent": user_agent},
            timeout=httpx.Timeout(30),
            transport=transport,
            follow_redirects=True,
        )
        self._limiter = RateLimiter(requests_per_second, sleep=sleep)
        self._sleep = sleep

    def __enter__(self) -> ImageDownloader:
        return self

    def __exit__(self, *exc: object) -> None:
        self._http.close()

    def fetch(self, url: str, retries: int = 3) -> bytes:
        for attempt in range(retries + 1):
            self._limiter.wait()
            try:
                resp = self._http.get(url)
                if resp.status_code == 200 and resp.content:
                    return resp.content
                if resp.status_code not in RETRY_STATUSES:
                    raise YgoApiError(f"{url} -> HTTP {resp.status_code}")
            except httpx.TransportError as exc:
                if attempt == retries:
                    raise YgoApiError(f"network error on {url}: {exc}") from exc
            if attempt == retries:
                raise YgoApiError(f"{url} failed after retries")
            self._sleep(min(2**attempt, 30))
        raise AssertionError("unreachable")
