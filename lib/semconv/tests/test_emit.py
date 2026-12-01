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
from unittest import mock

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
    def setUp(self):
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.home = Path(home.name)
        env = mock.patch.dict(
            os.environ, {"HOME": home.name, "XDG_CONFIG_HOME": home.name + "/cfg"}
        )
        env.start()
        self.addCleanup(env.stop)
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
        lines = []
        for path in self.spool.glob(f"{signal}-*.jsonl"):
            lines += [json.loads(line) for line in path.read_text().splitlines()]
        return lines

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
        name = next(self.spool.glob("logs-*.jsonl")).name
        self.assertRegex(name, r"^logs-\d{4}-\d{2}-\d{2}\.jsonl$")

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
        self.assertEqual(list(self.spool.glob("*.jsonl")), [])

    def _log_records(self, receiver: _Receiver) -> list[dict]:
        return [
            r["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]
            for path, r in receiver.requests
            if path == "/v1/logs"
        ]

    def test_log_and_fault_keep_explicit_trace_and_span_ids(self):
        receiver = self._receiver()
        emit.log("hello", "info", {}, "1" * 32, span_id="2" * 16)
        emit.fault("fix.head_moved", "watcher", "retry", "1" * 32, "2" * 16)
        for record in self._log_records(receiver):
            self.assertEqual(record["traceId"], "1" * 32)
            self.assertEqual(record["spanId"], "2" * 16)

    def test_log_and_fault_inherit_ids_from_traceparent(self):
        receiver = self._receiver()
        emit.export_traceparent("1" * 32, "2" * 16)
        emit.log("inherited", "info", {})
        emit.log("other trace", "info", {}, "3" * 32)
        emit.log("other span", "info", {}, span_id="4" * 16)
        emit.fault("fix.head_moved", "watcher", "retry")
        emit.fault("fix.head_moved", "watcher", "retry", span_id="5" * 16)
        inherited, other_trace, other_span, fault, fault_span = self._log_records(
            receiver
        )
        self.assertEqual(
            (inherited["traceId"], inherited["spanId"]), ("1" * 32, "2" * 16)
        )
        self.assertEqual(other_trace["traceId"], "3" * 32)
        self.assertNotIn("spanId", other_trace)
        self.assertEqual(
            (other_span["traceId"], other_span["spanId"]), ("1" * 32, "4" * 16)
        )
        self.assertEqual(fault["eventName"], "tbhb.fault")
        self.assertEqual((fault["traceId"], fault["spanId"]), ("1" * 32, "2" * 16))
        self.assertEqual(
            (fault_span["traceId"], fault_span["spanId"]), ("1" * 32, "5" * 16)
        )

    def test_log_ignores_a_malformed_traceparent(self):
        receiver = self._receiver()
        os.environ["TRACEPARENT"] = f"00-{'1' * 32}-{'2' * 16}-zz"
        emit.log("malformed", "info", {})
        (record,) = self._log_records(receiver)
        self.assertNotIn("traceId", record)
        self.assertNotIn("spanId", record)

    def test_replay_keeps_a_record_appended_during_replay(self):
        self._configure("http://127.0.0.1:9")
        emit.log("old", "info", {})
        emit.log("retry", "info", {})
        receiver = self._receiver()
        post = emit._post

        def post_and_append(endpoint, signal, body):
            if b'"retry"' in body:
                return False
            # Another run appends while this one is replaying.
            with mock.patch.object(emit, "_post", return_value=False):
                self._configure("http://127.0.0.1:9")
                emit.log("new", "info", {})
                self._configure(receiver.endpoint)
            return post(endpoint, signal, body)

        with mock.patch.object(emit, "_post", side_effect=post_and_append):
            self.assertEqual(emit.replay(), 1)
        pending = [
            r["resourceLogs"][0]["scopeLogs"][0]["logRecords"][0]["body"]
            for r in self._spooled("logs")
        ]
        self.assertCountEqual(
            pending, [{"stringValue": "new"}, {"stringValue": "retry"}]
        )
        self.assertEqual(list(self.spool.glob("*.replay-*")), [])

    def test_export_traceparent_sets_the_environment(self):
        emit.export_traceparent("c" * 32, "d" * 16)
        self.assertEqual(os.environ["TRACEPARENT"], f"00-{'c' * 32}-{'d' * 16}-01")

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
