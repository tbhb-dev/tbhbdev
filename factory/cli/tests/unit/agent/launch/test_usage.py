"""Test Antigravity quota usage checks via Mimir."""

import http.client
import json

import pytest

from tbhbdev.agent.launch import usage


class _FakeResponse:
    def __init__(self, status: int, body: object) -> None:
        self.status = status
        self._body = json.dumps(body).encode()

    def read(self) -> bytes:
        return self._body


class _FakeConn:
    def __init__(self, responses: list[_FakeResponse | Exception]) -> None:
        self.calls: list[tuple[str, str]] = []
        self._responses = responses

    def __call__(self, host: str, timeout: int) -> _FakeConn:
        del host, timeout
        return self

    def request(self, method: str, path: str) -> None:
        self.calls.append((method, path))
        first = self._responses[0]
        if isinstance(first, Exception):
            self._responses.pop(0)
            raise first

    def getresponse(self) -> _FakeResponse:
        resp = self._responses.pop(0)
        assert isinstance(resp, _FakeResponse)
        return resp

    def close(self) -> None:
        pass


def test_read_agy_usage_requires_url_and_valid_scheme(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("TBHB_MIMIR_URL", raising=False)
    with pytest.raises(OSError, match="TBHB_MIMIR_URL is not set"):
        usage.read_agy_usage("acct")
    monkeypatch.setenv("TBHB_MIMIR_URL", "ftp://mimir")
    with pytest.raises(ValueError, match="invalid mimir URL"):
        usage.read_agy_usage("acct")


def test_read_agy_usage_queries_mimir_and_parses_windows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    util = {
        "status": "success",
        "data": {
            "result": [
                {
                    "metric": {
                        "agent_plan_window": "5h",
                        "agent_plan_bucket": "gemini",
                        "agent_capacity_freshness": "fresh",
                    },
                    "value": [100.0, "0.97"],
                }
            ]
        },
    }
    reset = {
        "status": "success",
        "data": {
            "result": [
                {
                    "metric": {
                        "agent_plan_window": "5h",
                        "agent_plan_bucket": "gemini",
                    },
                    "value": [100.0, "200.0"],
                }
            ]
        },
    }
    conn = _FakeConn([_FakeResponse(200, util), _FakeResponse(200, reset)])
    monkeypatch.setattr(http.client, "HTTPConnection", conn)
    monkeypatch.setenv("TBHB_MIMIR_URL", "http://mimir.example.net:9009")

    windows = usage.read_agy_usage("acct")
    assert windows == (usage.AgyWindow("5h", "gemini", 0.97, 200.0, 100.0, "fresh"),)
    assert all(path.startswith("/api/v1/query?query=") for _, path in conn.calls)


@pytest.mark.parametrize(
    ("response", "exc_type", "match"),
    [
        (OSError("down"), OSError, "mimir query failed"),
        (_FakeResponse(500, {}), OSError, "mimir returned HTTP 500"),
        (_FakeResponse(200, {"status": "error"}), ValueError, "did not succeed"),
        (
            _FakeResponse(200, {"status": "success", "data": []}),
            OSError,
            "missing result list",
        ),
    ],
)
def test_read_agy_usage_rejects_mimir_errors(
    monkeypatch: pytest.MonkeyPatch,
    response: _FakeResponse | Exception,
    exc_type: type[Exception],
    match: str,
) -> None:
    conn = _FakeConn([response])
    monkeypatch.setattr(http.client, "HTTPSConnection", conn)
    monkeypatch.setenv("TBHB_MIMIR_URL", "https://mimir.example.net/prometheus/")
    with pytest.raises(exc_type, match=match):
        usage.read_agy_usage("acct")
    assert conn.calls[0][1].startswith("/prometheus/api/v1/query?query=")
