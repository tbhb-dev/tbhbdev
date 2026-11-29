"""A run-free sender posts one record to a local collector, whatever it answers."""

import http.client
import json
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from socketserver import StreamRequestHandler
from typing import TYPE_CHECKING, override

import pytest

from tbhbdev.run_telemetry import records

if TYPE_CHECKING:
    from collections.abc import Iterator

KEYS = {"tbhb.run.id": "run-1", "host.name": "box"}


class Collector(ThreadingHTTPServer):
    def __init__(self, status: int, delay: float) -> None:
        self.received: list[tuple[str, bytes]] = []
        collector = self

        class Handler(StreamRequestHandler):
            @override
            def handle(self) -> None:
                path = self.rfile.readline().decode().split(" ")[1]
                headers = http.client.parse_headers(self.rfile)
                body = self.rfile.read(int(headers["Content-Length"]))
                collector.received.append((path, body))
                time.sleep(delay)
                reply = f"HTTP/1.1 {status} X\r\nContent-Length: 0\r\n\r\n"
                self.wfile.write(reply.encode())

        super().__init__(("127.0.0.1", 0), Handler)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_port}"


@pytest.fixture(params=[(200, 0.0), (500, 0.0), (200, 2.0)], ids=["ok", "500", "slow"])
def collector(request: pytest.FixtureRequest) -> Iterator[Collector]:
    status, delay = request.param
    with Collector(status, delay) as server:
        threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        ).start()
        yield server
        server.shutdown()


def test_posts_one_record_with_run_keys(collector: Collector) -> None:
    records.send(collector.url + "/", KEYS, "hello")

    [(path, raw)] = collector.received
    assert path == "/v1/logs"
    [resource] = json.loads(raw)["resourceLogs"]
    attributes = {
        a["key"]: a["value"]["stringValue"] for a in resource["resource"]["attributes"]
    }
    assert attributes == KEYS
    [record] = resource["scopeLogs"][0]["logRecords"]
    assert record["body"] == {"stringValue": "hello"}


def test_failure_returns_quickly_without_raising(collector: Collector) -> None:
    started = time.monotonic()

    records.send(collector.url, KEYS, "hello")

    assert time.monotonic() - started < 0.3


def test_unreachable_endpoint_returns_quickly_without_raising() -> None:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    started = time.monotonic()

    records.send(f"http://127.0.0.1:{port}", KEYS, "hello")

    assert time.monotonic() - started < 0.3
