"""Run index records reach the collector without delaying or exposing run logs."""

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

from tbhbdev.agent.run_host import record_export
from tbhbdev.testing.builders.agent_host_example import make_run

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


@pytest.mark.parametrize("field", ["rc", "exit_code"])
@pytest.mark.parametrize("kind", ["start", "end"])
def test_sends_one_record(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
    kind: str,
    field: str,
) -> None:
    endpoint, received, answer = collector
    answer.set()
    run = make_run(tmp_path)
    run.settings = dataclasses.replace(run.settings, otel_endpoint=endpoint + "/")
    code = 0 if kind == "end" else None
    entry: dict[str, object] = {"run": run.files.name, "started": 1000}
    if kind == "end":
        entry.update(
            ended=1001,
            error_tail=["private", "é"],
            phase_seconds={"worktree": 1.0},
            first_bazel={"wall_seconds": 5.0, "server_start_seconds": 0.5},
        )
    stored = entry | {"exit_code": code}
    exported = stored.copy()
    if kind == "end":
        del exported["error_tail"]
        exported["error_tail_bytes"] = 10

    record_export.append(run, entry | {field: code})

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
        "tbhb.run.profile": run.request.profile.value,
    }
    [scope] = resource["scopeLogs"]
    [log] = scope["logRecords"]
    attrs = {attr["key"]: attr["value"] for attr in log["attributes"]}
    assert attrs.pop("tbhb.record") == {"stringValue": kind}
    if kind == "end":
        assert attrs.pop("process.exit.code") == {"intValue": "0"}
        assert attrs.pop("event.name") == {"stringValue": "tbhb.run.end"}
        assert attrs.pop("tbhb.run.duration") == {"doubleValue": 1.0}
        assert attrs["tbhb.run.expects_commit"] == {"boolValue": False}
        assert attrs["tbhb.run.rc_class"] == {"stringValue": "ok"}
    else:
        assert not attrs
    assert json.loads(log["body"]["stringValue"]) == exported
    assert b"private" not in payload
    assert json.loads((run.files.root / "index.jsonl").read_text()) == stored
    assert not run.files.path("log").exists()


def test_each_run_end_cause_stays_on_its_own_record(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
) -> None:
    endpoint, received, answer = collector
    answer.set()
    runs = [
        make_run(tmp_path / name, expect_commit=expects)
        for name, expects in (("first", True), ("second", False))
    ]
    for run, rc in zip(runs, (6, 0), strict=True):
        run.settings = dataclasses.replace(run.settings, otel_endpoint=endpoint)
        record_export.append(
            run, {"run": run.files.name, "exit_code": rc, "ended": 2000}
        )

    faults = []
    for _, _, payload in received:
        [log] = json.loads(payload)["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        faults.append(
            [a["value"] for a in log["attributes"] if a["key"] == "tbhb.fault.type"]
        )
    assert faults == [[{"stringValue": "run.no_commit"}], []]


@pytest.mark.parametrize("refused", [True, False])
def test_failure_preserves_index_and_logs_once(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
    refused: bool,
) -> None:
    endpoint, received, _ = collector
    run = make_run(tmp_path)
    entry: dict[str, object] = {"run": run.files.name, "exit_code": 1, "ended": 1001}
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
    entry: dict[str, object] = {"run": run.files.name, "exit_code": None}

    record_export.append(run, entry)

    assert not received
    assert json.loads((run.files.root / "index.jsonl").read_text()) == entry
    assert not run.files.path("log").exists()


def test_append_ended_resource_comes_from_the_host_row(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
) -> None:
    endpoint, received, answer = collector
    answer.set()
    entry: dict[str, object] = {
        "run": "lost",
        "host": "example-host",
        "account": "example-account",
        "exit_code": 137,
        "ended": 1001,
    }

    record_export.append_ended(tmp_path, endpoint, entry)

    [(_, _, payload)] = received
    [resource] = json.loads(payload)["resourceLogs"]
    attributes = {
        attr["key"]: attr["value"]["stringValue"]
        for attr in resource["resource"]["attributes"]
    }
    assert attributes == {
        "service.name": "tbhbdev-run-host",
        "host.name": "example-host",
        "tbhb.account": "example-account",
        "tbhb.run.id": "lost",
    }


@pytest.mark.parametrize("missing", ["host", "account", "run"])
def test_append_ended_requires_every_identifier(tmp_path: Path, missing: str) -> None:
    entry: dict[str, object] = {"run": "lost", "host": "h", "account": "a"}
    del entry[missing]

    with pytest.raises(KeyError, match=missing):
        record_export.append_ended(tmp_path, "http://127.0.0.1:9", entry)


def test_append_ended_populates_or_preserves_usage_slices(
    tmp_path: Path,
    collector: tuple[str, list[tuple[str, str, bytes]], threading.Event],
) -> None:
    endpoint, received, answer = collector
    answer.set()
    base_entry: dict[str, object] = {
        "run": "lost",
        "host": "example-host",
        "account": "example-account",
        "exit_code": 137,
        "ended": 1001,
    }
    record_export.append_ended(tmp_path, endpoint, base_entry)
    [resource] = json.loads(received[-1][2])["resourceLogs"]
    [log] = resource["scopeLogs"][0]["logRecords"]
    exported_missing = json.loads(log["body"]["stringValue"])
    expected_unmeasured = [
        dict.fromkeys(("units", "allowance", "reset_start", "reset_end"))
        | {"run_id": "lost", "account": "example-account", "basis": "unmeasured"}
    ]
    assert exported_missing["usage_slices"] == expected_unmeasured
    row_missing = json.loads((tmp_path / "index.jsonl").read_text().splitlines()[-1])
    assert row_missing["usage_slices"] == expected_unmeasured

    receipt = {
        "run_id": "lost-measured",
        "account": "example-account",
        "started_at": 100,
        "ended_at": 200,
        "charged_units": 42,
        "windows": [{"reset_start": 0, "reset_end": 1000, "allowance": 500}],
    }
    (tmp_path / "lost-measured.provider-usage.json").write_text(json.dumps(receipt))
    measured_entry = {**base_entry, "run": "lost-measured"}
    record_export.append_ended(tmp_path, endpoint, measured_entry)
    [resource] = json.loads(received[-1][2])["resourceLogs"]
    [log] = resource["scopeLogs"][0]["logRecords"]
    exported_measured = json.loads(log["body"]["stringValue"])
    expected_measured = [
        {
            "run_id": "lost-measured",
            "account": "example-account",
            "units": 42,
            "allowance": 500,
            "reset_start": 0.0,
            "reset_end": 1000.0,
            "basis": "measured",
        }
    ]
    assert exported_measured["usage_slices"] == expected_measured
    row_measured = json.loads((tmp_path / "index.jsonl").read_text().splitlines()[-1])
    assert row_measured["usage_slices"] == expected_measured

    preset = [{"run_id": "lost", "account": "example-account", "basis": "custom"}]
    record_export.append_ended(tmp_path, None, {**base_entry, "usage_slices": preset})
    row_preset = json.loads((tmp_path / "index.jsonl").read_text().splitlines()[-1])
    assert row_preset["usage_slices"] == preset
