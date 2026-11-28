"""Run index records reach the collector without delaying or exposing run logs."""

from __future__ import annotations

import dataclasses
import http.client
import json
import socket
import threading
import time
from http.server import ThreadingHTTPServer
from socketserver import StreamRequestHandler
from typing import TYPE_CHECKING, override

import pytest
from agent_host_example import make_run

from tbhbdev.alpha.agent.run_host import record_export

if TYPE_CHECKING:
    from collections.abc import Iterator
    from pathlib import Path


@pytest.fixture
def collector() -> Iterator[tuple[str, list[tuple[str, str, bytes]], threading.Event]]:
    received: list[tuple[str, str, bytes]] = []
    answer = threading.Event()

    class Handler(StreamRequestHandler):
        @override
        def handle(self) -> None:
            request_line = self.rfile.readline().decode()
            if not request_line:
                return
            _, path, _ = request_line.split(" ", 2)
            headers = http.client.parse_headers(self.rfile)
            body = self.rfile.read(int(headers["Content-Length"]))
            received.append((path, headers["Content-Type"], body))
            if answer.wait(1):
                self.wfile.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True
        )
        worker.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", received, answer
        finally:
            server.shutdown()
            worker.join()


@pytest.mark.parametrize("kind", ["start", "end"])
def test_sends_one_record(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
    kind: str,
) -> None:
    endpoint, received, answer = collector
    answer.set()
    run = make_run(tmp_path)
    run.settings = dataclasses.replace(run.settings, otel_endpoint=endpoint + "/")
    entry: dict[str, object] = {"run": run.files.name, "rc": None, "started": 1000}
    exported = entry.copy()
    if kind == "end":
        entry.update(rc=1, ended=1001, error_tail=["private", "é"])
        exported.update(rc=1, ended=1001, error_tail_bytes=10)

    record_export.append(run, entry)

    [(path, content_type, payload)] = received
    assert (path, content_type) == ("/v1/logs", "application/json")
    [resource] = json.loads(payload)["resourceLogs"]
    assert {
        attr["key"]: attr["value"]["stringValue"]
        for attr in resource["resource"]["attributes"]
    } == {
        "service.name": "tbhbdev-run-host",
        "host.name": run.host.name,
        "tbhb.account": run.request.account,
        "tbhb.run.id": run.files.name,
    }
    [scope] = resource["scopeLogs"]
    [log] = scope["logRecords"]
    assert log["attributes"] == [{"key": "tbhb.record", "value": {"stringValue": kind}}]
    assert json.loads(log["body"]["stringValue"]) == exported
    assert b"private" not in payload
    assert json.loads((run.files.root / "index.jsonl").read_text()) == entry
    assert not run.files.path("log").exists()


@pytest.mark.parametrize("refused", [True, False])
def test_failure_preserves_index_and_logs_once(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
    refused: bool,
) -> None:
    endpoint, received, _ = collector
    run = make_run(tmp_path)
    entry: dict[str, object] = {"run": run.files.name, "rc": 1, "ended": 1001}
    with socket.socket() as closed:
        closed.bind(("127.0.0.1", 0))
        if refused:
            endpoint = f"http://127.0.0.1:{closed.getsockname()[1]}"
        run.settings = dataclasses.replace(run.settings, otel_endpoint=endpoint)
        started = time.monotonic()
        record_export.append(run, entry)
        # Allow scheduling and local index I/O around the 250 ms send budget.
        assert time.monotonic() - started < 0.30

    assert len(received) == (0 if refused else 1)
    assert json.loads((run.files.root / "index.jsonl").read_text()) == entry
    assert run.files.path("log").read_text().splitlines() == [
        "run record telemetry export failed"
    ]


def test_without_endpoint_only_appends_index(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    endpoint, received, _ = collector
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", endpoint)
    run = make_run(tmp_path)
    assert run.settings.otel_endpoint is None
    entry: dict[str, object] = {"run": run.files.name, "rc": None}

    record_export.append(run, entry)

    assert not received
    assert json.loads((run.files.root / "index.jsonl").read_text()) == entry
    assert not run.files.path("log").exists()
