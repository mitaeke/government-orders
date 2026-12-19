"""The polite HTTP client: what it retries and what it reports."""

from __future__ import annotations

import pytest
import requests

import govorders.sources.http as http
from govorders.config import get_settings


class _Resp:
    def __init__(self, status: int = 200, body: bytes = b"%PDF-1.7"):
        self.status_code = status
        self.content = body
        self.headers: dict[str, str] = {}


class _Session:
    """Raises the queued exceptions in turn, then answers."""

    def __init__(self, *errors: Exception):
        self.errors = list(errors)
        self.headers: dict[str, str] = {}
        self.cookies = None
        self.calls = 0

    def get(self, url, **_kw):
        self.calls += 1
        if self.errors:
            raise self.errors.pop(0)
        return _Resp()


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch):
    monkeypatch.setattr(http.time, "sleep", lambda _s: None)


def _client(session: _Session) -> http.PoliteClient:
    return http.PoliteClient(get_settings(), min_interval_s=0, session=session)


BROKEN = requests.exceptions.ChunkedEncodingError("Connection broken: IncompleteRead(161265 bytes read, "
                                                  "433490 more expected)")


def test_a_transfer_that_broke_off_is_tried_again():
    s = _Session(BROKEN)
    resp = _client(s).get("https://www.bseindia.com/x.pdf", retries=2)
    assert resp.content == b"%PDF-1.7" and s.calls == 2


def test_a_transfer_that_keeps_breaking_is_a_fetch_error_not_a_crash():
    """The caller (the capture of a day's filings) counts a FetchError as one failed download and carries on; any
    other exception would stop the whole history walk."""
    s = _Session(BROKEN, BROKEN, BROKEN)
    with pytest.raises(http.FetchError, match="ChunkedEncodingError"):
        _client(s).get("https://www.bseindia.com/x.pdf", retries=2)
    assert s.calls == 3


def test_other_request_errors_are_fetch_errors_without_retries():
    s = _Session(requests.exceptions.TooManyRedirects("Exceeded 30 redirects."))
    with pytest.raises(http.FetchError, match="TooManyRedirects"):
        _client(s).get("https://www.bseindia.com/x.pdf", retries=2)
    assert s.calls == 1
