"""Polite, resilient HTTP client.

* per-host minimum interval between requests (default 1 s), thread-safe;
* retries with exponential backoff + jitter on timeouts, connection errors, broken transfers, 429 and 5xx
  (honours ``Retry-After``);
* a per-host circuit breaker so a host that keeps failing is left alone for a while;
* a cookie-keeping session (BSE's API needs a warmed-up session, like a normal visitor).

Built on ``requests``: it is what the access pattern was verified with (BSE's edge rejects
some other clients' requests even with identical headers).
"""

from __future__ import annotations

import contextlib
import logging
import random
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

import requests

from govorders.config import Settings, get_settings

log = logging.getLogger(__name__)

RETRY_STATUS = {408, 425, 429, 500, 502, 503, 504}
# a transfer that broke off part way (BSE's servers drop long downloads now and then) is retried like a timeout
RETRY_ERRORS = (requests.Timeout, requests.ConnectionError, requests.exceptions.ChunkedEncodingError,
                requests.exceptions.ContentDecodingError)


class FetchError(RuntimeError):
    def __init__(self, url: str, message: str, status: int | None = None):
        super().__init__(f"{message} ({url})")
        self.url = url
        self.status = status


class CircuitOpen(FetchError):
    pass


@dataclass
class _HostState:
    lock: threading.Lock = field(default_factory=threading.Lock)
    last_request: float = 0.0
    consecutive_failures: int = 0
    open_until: float = 0.0


class PoliteClient:
    """Synchronous HTTP client with per-host pacing, retries and a circuit breaker."""

    def __init__(
        self,
        settings: Settings | None = None,
        *,
        headers: dict[str, str] | None = None,
        min_interval_s: float | None = None,
        breaker_threshold: int = 6,
        breaker_cooldown_s: float = 300.0,
        session: requests.Session | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self.min_interval_s = self.settings.min_interval_s if min_interval_s is None else min_interval_s
        self.breaker_threshold = breaker_threshold
        self.breaker_cooldown_s = breaker_cooldown_s
        base_headers = {
            "User-Agent": self.settings.user_agent,
            "Accept": "*/*",
            "Accept-Language": "en-US,en;q=0.9",
        }
        base_headers.update(headers or {})
        self._client = session or requests.Session()
        self._client.headers.update(base_headers)
        self.timeout = (20.0, self.settings.timeout_s)
        self._hosts: dict[str, _HostState] = {}
        self._hosts_lock = threading.Lock()

    # -- pacing -----------------------------------------------------------------------------
    def _state(self, host: str) -> _HostState:
        with self._hosts_lock:
            return self._hosts.setdefault(host, _HostState())

    def _pace(self, st: _HostState) -> None:
        wait = st.last_request + self.min_interval_s - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        st.last_request = time.monotonic()

    # -- public API ---------------------------------------------------------------------------
    @property
    def cookies(self):
        return self._client.cookies

    def get(
        self,
        url: str,
        *,
        params: dict | None = None,
        headers: dict[str, str] | None = None,
        ok_status: tuple[int, ...] = (200,),
        retries: int | None = None,
    ) -> requests.Response:
        """GET ``url``; returns the response when its status is in ``ok_status``.

        Raises :class:`FetchError` for other statuses (after retries for retryable ones)
        and :class:`CircuitOpen` if the host's breaker is open.
        """
        host = urlsplit(url).netloc
        st = self._state(host)
        retries = self.settings.max_retries if retries is None else retries
        attempt = 0
        while True:
            with st.lock:
                if st.open_until > time.monotonic():
                    raise CircuitOpen(url, f"circuit open for {host}")
                self._pace(st)
                fatal = False
                try:
                    resp = self._client.get(url, params=params, headers=headers, timeout=self.timeout)
                except RETRY_ERRORS as exc:
                    resp = None
                    err: str | None = f"{type(exc).__name__}: {exc}"
                except requests.RequestException as exc:  # a bad URL, too many redirects…: no use asking again
                    resp, fatal = None, True
                    err = f"{type(exc).__name__}: {exc}"
                else:
                    err = None
            if resp is not None and resp.status_code in ok_status:
                st.consecutive_failures = 0
                return resp
            status = resp.status_code if resp is not None else None
            retryable = not fatal and (resp is None or status in RETRY_STATUS)
            if not retryable or attempt >= retries:
                self._record_failure(st, host, hard=retryable)
                raise FetchError(url, err or f"HTTP {status}", status)
            attempt += 1
            delay = min(60.0, 2.0**attempt) + random.uniform(0, 1.0)
            if resp is not None and (ra := resp.headers.get("Retry-After")):
                with contextlib.suppress(ValueError):
                    delay = max(delay, min(300.0, float(ra)))
            log.warning("retry %d/%d for %s in %.1fs (%s)", attempt, retries, url, delay, err or status)
            time.sleep(delay)

    def _record_failure(self, st: _HostState, host: str, *, hard: bool) -> None:
        if not hard:
            return
        st.consecutive_failures += 1
        if st.consecutive_failures >= self.breaker_threshold:
            st.open_until = time.monotonic() + self.breaker_cooldown_s
            st.consecutive_failures = 0
            log.error("circuit opened for %s for %.0fs", host, self.breaker_cooldown_s)

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *exc) -> None:
        self.close()
