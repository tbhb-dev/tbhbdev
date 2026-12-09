# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the emitter posts OTLP JSON, spools failures and replays them."""

import json
import os
import re
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest
from pytest_mock import MockerFixture
from tbhb_semconv import emit

_FAULT_YAML = Path(__file__).parents[1] / "model/tbhb/attributes/fault.yaml"
_MEMBER = re.compile(
    r"- id: \w+\n\s+value: ([\w.]+)\n(?:(?!- id:).*\n)*?\s+annotations: \{severity: (\w+)"
)


class _Receiver:
    """A local OTLP/HTTP receiver that keeps each request it gets."""

    def __init__(self, delay: float = 0.0):
        self.requests: list[tuple[str, dict]] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = self.rfile.read(int(self.headers["Content-Length"]))
                time.sleep(delay)
                try:
                    outer.requests.append((self.path, json.loads(body)))
                    self.send_response(200)
                    self.end_headers()
                except OSError:
                    pass

            def log_message(self, *args):
                pass

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class EmitTest(unittest.TestCase):
    @pytest.fixture(autouse=True)
    def _inject_mocker(self, mocker: MockerFixture) -> None:
        self.mocker = mocker

    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        self.mocker.patch.dict(
            os.environ, {"HOME": home.name, "XDG_CONFIG_HOME": home.name + "/cfg"}
        )
        os.environ.pop("TRACEPARENT", None)
        self.spool = self.home / ".local/state/tbhb/telemetry/spool"

    def _configure(self, endpoint: str):
        config = self.home / "cfg/tbhbdev/config.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text(f'[agent.otel]\nendpoint = "{endpoint}"\n')

    def _receiver(self, delay: float = 0.0) -> _Receiver:
        receiver = _Receiver(delay)
        self.addCleanup(receiver.close)
        self._configure(receiver.endpoint)
        return receiver

    def _spooled(self, signal: str) -> list[dict]:
        return [
            json.loads(path.read_text()) for path in self.spool.glob(f"{signal}-*.json")
        ]

    def test_pr_trace_id_matches_the_scheme_vectors(self):
        self.assertEqual(
            emit.pr_trace_id("tbhb-dev/tbhbdev", 640),
            "ebd655e7f3c8864632fbc3b4a18e54db",
        )
        self.assertEqual(
            emit.pr_trace_id("octo/repo", 1), "75f0ee0567aa1580b83f2208ac17b6a4"
        )

    def test_span_posts_otlp_json_with_the_resource_keys(self):
        receiver = self._receiver()
        trace_id = emit.pr_trace_id("octo/repo", 1)
        span_id = emit.span("review", trace_id, 10, 20, {"tbhb.run.role": "review"})
        path, payload = receiver.requests[0]
        self.assertEqual(path, "/v1/traces")
        resource = payload["resourceSpans"][0]["resource"]["attributes"]
        self.assertEqual(
            {a["key"] for a in resource},
            {"service.name", "service.namespace", "host.name", "tbhb.schema.version"},
        )
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(span["traceId"], trace_id)
        self.assertEqual(span["spanId"], span_id)
        self.assertEqual(span["name"], "review")
        self.assertEqual(span["startTimeUnixNano"], "10")
        self.assertEqual(span["endTimeUnixNano"], "20")
        self.assertEqual(
            span["attributes"],
            [{"key": "tbhb.run.role", "value": {"stringValue": "review"}}],
        )

    def test_log_posts_a_record_with_severity(self):
        receiver = self._receiver()
        emit.log("hello", "warn", {"tbhb.run.turns": 3}, "a" * 32)
        path, payload = receiver.requests[0]
        self.assertEqual(path, "/v1/logs")
        record = payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
        self.assertEqual(record["body"], {"stringValue": "hello"})
        self.assertEqual(record["severityNumber"], 13)
        self.assertEqual(record["severityText"], "WARN")
        self.assertEqual(record["traceId"], "a" * 32)
        self.assertEqual(
            record["attributes"],
            [{"key": "tbhb.run.turns", "value": {"intValue": "3"}}],
        )

    def test_allowlist_drops_unknown_attributes(self):
        receiver = self._receiver()
        emit.log(
            "x", "info", {"tbhb.run.id": "r1", "secret.token": "s", "tbhb.nope": 1}
        )
        record = receiver.requests[0][1]["resourceLogs"][0]["scopeLogs"][0][
            "logRecords"
        ][0]
        self.assertEqual([a["key"] for a in record["attributes"]], ["tbhb.run.id"])

    def test_refused_post_is_spooled_without_raising(self):
        self._configure("http://127.0.0.1:9")
        emit.log("lost", "error", {})
        emit.span("s", "b" * 32, 1, 2, {})
        self.assertEqual(len(self._spooled("logs")), 1)
        self.assertEqual(len(self._spooled("traces")), 1)
        name = next(self.spool.glob("logs-*.json")).name
        self.assertRegex(name, r"^logs-\d+-[0-9a-f]+\.json$")

    def test_each_failed_post_gets_its_own_file_with_no_temporary_left(self):
        self._configure("http://127.0.0.1:9")
        emit.log("one", "info", {})
        emit.log("two", "info", {})
        self.assertEqual(len(list(self.spool.glob("logs-*.json"))), 2)
        self.assertEqual([p.name for p in self.spool.glob("*.tmp")], [])

    def test_slow_post_is_spooled_within_the_timeout(self):
        receiver = self._receiver(delay=1.0)
        started = time.monotonic()
        emit.log("slow", "info", {})
        self.assertLess(time.monotonic() - started, 0.9)
        self.assertEqual(len(self._spooled("logs")), 1)
        self.assertEqual(receiver.requests, [])

    def test_missing_endpoint_posts_and_spools_nothing(self):
        emit.log("quiet", "info", {})
        self.assertFalse(self.spool.exists())

    def test_replay_posts_the_spool_and_keeps_what_still_fails(self):
        self._configure("http://127.0.0.1:9")
        emit.log("one", "info", {})
        emit.log("two", "info", {})
        self.assertEqual(emit.replay(), 0)
        self.assertEqual(len(self._spooled("logs")), 2)
        receiver = self._receiver()
        self.assertEqual(emit.replay(), 2)
        self.assertEqual(len(receiver.requests), 2)
        self.assertEqual(list(self.spool.iterdir()), [])

    def test_replay_keeps_a_record_appended_while_it_runs(self):
        self._configure("http://127.0.0.1:9")
        emit.log("one", "info", {})
        emit.log("two", "info", {})
        receiver = self._receiver()
        real_post = emit._post
        appended = []
        offline = []

        def post(endpoint, signal, body):
            if offline:
                return False
            if not appended:
                appended.append(True)
                offline.append(True)
                emit.log("three", "info", {})
                offline.clear()
            return real_post(endpoint, signal, body)

        self.mocker.patch.object(emit, "_post", autospec=True, side_effect=post)
        self.assertEqual(emit.replay(), 2)
        self.assertEqual(len(receiver.requests), 2)
        kept = self._spooled("logs")
        self.assertEqual(len(kept), 1)
        record = kept[0]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
        self.assertEqual(record["body"]["stringValue"], "three")

    def test_replay_that_raises_leaves_the_unsent_records_for_the_next(self):
        self._configure("http://127.0.0.1:9")
        for name in ("one", "two", "three"):
            emit.log(name, "info", {})
        receiver = self._receiver()
        real_post = emit._post
        calls = []

        def post(endpoint, signal, body):
            calls.append(body)
            if len(calls) == 2:
                raise RuntimeError("crash")
            return real_post(endpoint, signal, body)

        self.mocker.patch.object(emit, "_post", autospec=True, side_effect=post)
        with self.assertRaises(RuntimeError):
            emit.replay()
        self.assertEqual(len(self._spooled("logs")), 2)
        self.assertEqual(emit.replay(), 2)
        self.assertEqual(len(receiver.requests), 3)
        self.assertEqual(list(self.spool.iterdir()), [])

    def _legacy(self, *names: str) -> Path:
        self.spool.mkdir(parents=True, exist_ok=True)
        path = self.spool / "logs-2026-11-01.jsonl"
        lines = [json.dumps({"name": name}) for name in names]
        path.write_text("\n".join(lines) + "\n")
        return path

    def test_replay_posts_each_legacy_line_and_deletes_the_file(self):
        path = self._legacy("one", "two")
        receiver = self._receiver()
        self.assertEqual(emit.replay(), 2)
        self.assertEqual(
            [body for _, body in receiver.requests], [{"name": "one"}, {"name": "two"}]
        )
        self.assertFalse(path.exists())

    def test_replay_keeps_only_the_legacy_lines_that_fail(self):
        path = self._legacy("one", "two", "three")
        receiver = self._receiver()
        real_post = emit._post

        def post(endpoint, signal, body):
            return json.loads(body)["name"] != "two" and real_post(
                endpoint, signal, body
            )

        patched = self.mocker.patch.object(
            emit, "_post", autospec=True, side_effect=post
        )
        self.assertEqual(emit.replay(), 2)
        self.assertEqual(len(receiver.requests), 2)
        self.assertEqual(path.read_text(), json.dumps({"name": "two"}) + "\n")
        patched.side_effect = real_post
        self.assertEqual(emit.replay(), 1)
        self.assertFalse(path.exists())

    def test_export_traceparent_sets_the_environment(self):
        emit.export_traceparent("c" * 32, "d" * 16)
        self.assertEqual(os.environ["TRACEPARENT"], f"00-{'c' * 32}-{'d' * 16}-01")

    def _record(self, receiver: _Receiver) -> dict:
        payload = receiver.requests[0][1]
        return payload["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]

    def _post(self, call: str):
        if call == "log":
            emit.log("hello", "info", {})
        else:
            emit.fault("sandbox.lost", "run_host", "stop")

    def test_valid_traceparent_gives_log_and_fault_their_ids(self):
        for call in ("log", "fault"):
            with self.subTest(call=call):
                receiver = self._receiver()
                os.environ["TRACEPARENT"] = f"00-{'c' * 32}-{'d' * 16}-01"
                self._post(call)
                record = self._record(receiver)
                self.assertEqual(record["traceId"], "c" * 32)
                self.assertEqual(record["spanId"], "d" * 16)

    def test_invalid_or_absent_traceparent_leaves_the_record_without_ids(self):
        invalid = [
            "",
            "garbage",
            f"00-{'c' * 31}-{'d' * 16}-01",
            f"00-{'0' * 32}-{'d' * 16}-01",
            f"00-{'c' * 32}-{'0' * 16}-01",
            f"00-{'C' * 32}-{'d' * 16}-01",
            f"ff-{'c' * 32}-{'d' * 16}-01",
        ]
        for call in ("log", "fault"):
            for value in [None, *invalid]:
                with self.subTest(call=call, traceparent=value):
                    receiver = self._receiver()
                    os.environ.pop("TRACEPARENT", None)
                    if value is not None:
                        os.environ["TRACEPARENT"] = value
                    self._post(call)
                    record = self._record(receiver)
                    self.assertNotIn("traceId", record)
                    self.assertNotIn("spanId", record)

    def test_explicit_span_id_wins_over_traceparent(self):
        os.environ["TRACEPARENT"] = f"00-{'c' * 32}-{'d' * 16}-01"
        for call in ("log", "fault"):
            with self.subTest(call=call):
                receiver = self._receiver()
                if call == "log":
                    emit.log("hi", "info", {}, span_id="e" * 16)
                else:
                    emit.fault("sandbox.lost", "run_host", "stop", span_id="e" * 16)
                record = self._record(receiver)
                self.assertEqual(record["traceId"], "c" * 32)
                self.assertEqual(record["spanId"], "e" * 16)

    def test_explicit_trace_id_ignores_the_traceparent_span(self):
        receiver = self._receiver()
        os.environ["TRACEPARENT"] = f"00-{'c' * 32}-{'d' * 16}-01"
        emit.log("hi", "info", {}, "a" * 32)
        record = self._record(receiver)
        self.assertEqual(record["traceId"], "a" * 32)
        self.assertNotIn("spanId", record)

    def test_fault_writes_one_record_at_the_types_severity(self):
        receiver = self._receiver()
        emit.fault("sandbox.secret_found", "run_host", "stop", "e" * 32)
        records = [
            r["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
            for _, r in receiver.requests
        ]
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0]["eventName"], "tbhb.fault")
        self.assertEqual(records[0]["severityText"], "FATAL")
        self.assertEqual(records[0]["severityNumber"], 21)
        attributes = {
            a["key"]: a["value"]["stringValue"] for a in records[0]["attributes"]
        }
        self.assertEqual(attributes["error.type"], "sandbox.secret_found")
        self.assertEqual(attributes["tbhb.fault.type"], "sandbox.secret_found")
        self.assertIn("run_host", records[0]["body"]["stringValue"])
        self.assertIn("stop", records[0]["body"]["stringValue"])

    def test_every_fault_type_severity_matches_the_model(self):
        members = _MEMBER.findall(_FAULT_YAML.read_text())
        self.assertGreater(len(members), 100)
        for value, severity in members:
            self.assertEqual(emit.fault_severity(value), severity, value)


if __name__ == "__main__":
    unittest.main()
