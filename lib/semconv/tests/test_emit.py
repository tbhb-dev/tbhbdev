# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the emitter posts OpenTelemetry JSON and spools what it cannot post."""

import http.server
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import ClassVar
from unittest import mock

from tbhb_semconv import emit


class _Receiver(http.server.BaseHTTPRequestHandler):
    posts: ClassVar[list[tuple[str, dict]]] = []
    delay = 0.0
    status = 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        time.sleep(self.delay)
        self.posts.append((self.path, json.loads(body)))
        self.send_response(self.status)
        self.end_headers()

    def log_message(self, *args):
        pass


def _attrs(items):
    return {a["key"]: next(iter(a["value"].values())) for a in items}


def _log_record(body):
    (record,) = body["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
    return record


class EmitTest(unittest.TestCase):
    def setUp(self):
        _Receiver.posts, _Receiver.delay, _Receiver.status = [], 0.0, 200
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Receiver)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.endpoint = f"http://127.0.0.1:{self.server.server_port}"
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        patch = mock.patch.dict(os.environ, {"HOME": home.name})
        patch.start()
        self.addCleanup(patch.stop)
        os.environ.pop("TRACEPARENT", None)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.spool = Path(home.name) / ".local/state/tbhb/telemetry/spool"
        self.emitter = emit.Emitter("test-script", endpoint=self.endpoint)

    def spooled(self, signal):
        return [
            json.loads(line)
            for path in sorted(self.spool.glob(f"{signal}-*.jsonl"))
            for line in path.read_text().splitlines()
        ]

    def log_records(self):
        return [
            _log_record(body) for path, body in _Receiver.posts if path == "/v1/logs"
        ]

    def test_pr_trace_id_vectors(self):
        self.assertEqual(
            emit.pr_trace_id("tbhb-dev/tbhbdev", 640),
            "ebd655e7f3c8864632fbc3b4a18e54db",
        )
        self.assertEqual(emit.pr_trace_id("a/b", 1), "4049ac71cd026c503b042036eddee505")

    def test_span_posts_an_otlp_trace_with_the_resource_keys(self):
        trace_id = emit.pr_trace_id("a/b", 1)
        with self.emitter.span("step", trace_id, {"tbhb.run.id": "r1"}) as span_id:
            pass
        ((path, body),) = _Receiver.posts
        self.assertEqual(path, "/v1/traces")
        resource = body["resourceSpans"][0]["resource"]["attributes"]
        self.assertEqual(
            sorted(a["key"] for a in resource),
            ["host.name", "service.name", "service.namespace", "tbhb.schema.version"],
        )
        self.assertEqual(_attrs(resource)["service.name"], "test-script")
        span = body["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(span["name"], "step")
        self.assertEqual(span["traceId"], trace_id)
        self.assertEqual(span["spanId"], span_id)
        self.assertRegex(span_id, r"^[0-9a-f]{16}$")
        self.assertLessEqual(
            int(span["startTimeUnixNano"]), int(span["endTimeUnixNano"])
        )
        self.assertEqual(_attrs(span["attributes"]), {"tbhb.run.id": "r1"})

    def test_span_that_raises_records_error_type_and_reraises(self):
        with (
            self.assertRaises(ValueError),
            self.emitter.span("step", emit.pr_trace_id("a/b", 1)),
        ):
            raise ValueError("boom")
        span = _Receiver.posts[0][1]["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        self.assertEqual(_attrs(span["attributes"])["error.type"], "ValueError")
        self.assertEqual(span["status"]["code"], 2)

    def test_allowlist_drops_unknown_attributes(self):
        self.emitter.log("hello", "info", {"tbhb.run.id": "r1", "user.email": "x@y"})
        record = _Receiver.posts[0][1]["resourceLogs"][0]["scopeLogs"][0]["logRecords"][
            0
        ]
        self.assertEqual(_attrs(record["attributes"]), {"tbhb.run.id": "r1"})
        self.assertEqual(record["body"], {"stringValue": "hello"})
        self.assertEqual(record["severityNumber"], 9)

    def test_fault_writes_one_record_with_the_error_type(self):
        self.emitter.fault("fix.head_moved", "watcher", "retry", severity="warn")
        ((path, body),) = _Receiver.posts
        self.assertEqual(path, "/v1/logs")
        (record,) = body["resourceLogs"][0]["scopeLogs"][0]["logRecords"]
        self.assertEqual(record["eventName"], "tbhb.fault")
        self.assertEqual(record["severityNumber"], 13)
        self.assertEqual(record["severityText"], "WARN")
        self.assertEqual(
            _attrs(record["attributes"]),
            {"tbhb.fault.type": "fix.head_moved", "error.type": "fix.head_moved"},
        )
        self.assertEqual(record["body"], {"stringValue": "watcher: retry"})

    def test_log_posts_explicit_trace_and_span_ids(self):
        trace_id = "1" * 32
        span_id = "2" * 16
        self.emitter.log("hello", "info", trace_id=trace_id, span_id=span_id)
        (record,) = self.log_records()
        self.assertEqual(record["traceId"], trace_id)
        self.assertEqual(record["spanId"], span_id)

    def test_fault_posts_explicit_trace_id(self):
        trace_id = "1" * 32
        self.emitter.fault("fix.head_moved", "watcher", "retry", trace_id=trace_id)
        (record,) = self.log_records()
        self.assertEqual(record["eventName"], "tbhb.fault")
        self.assertEqual(record["traceId"], trace_id)

    def test_log_uses_traceparent_unless_ids_are_explicit(self):
        trace_id = "1" * 32
        span_id = "2" * 16
        other_trace_id = "3" * 32
        other_span_id = "4" * 16
        emit.export_traceparent(trace_id, span_id)
        self.emitter.log("inherited", "info")
        self.emitter.log("other trace", "info", trace_id=other_trace_id)
        self.emitter.log("other span", "info", span_id=other_span_id)
        inherited, other_trace, other_span = self.log_records()
        self.assertEqual(inherited["traceId"], trace_id)
        self.assertEqual(inherited["spanId"], span_id)
        self.assertEqual(other_trace["traceId"], other_trace_id)
        self.assertNotIn("spanId", other_trace)
        self.assertEqual(other_span["traceId"], trace_id)
        self.assertEqual(other_span["spanId"], other_span_id)

    def test_log_ignores_malformed_traceparent(self):
        trace_id = "1" * 32
        span_id = "2" * 16
        emit.export_traceparent(trace_id, span_id)
        self.emitter.log("valid", "info")
        os.environ["TRACEPARENT"] = f"00-{trace_id}-{span_id}-zz"
        self.emitter.log("malformed", "info")
        valid, malformed = self.log_records()
        self.assertEqual(valid["traceId"], trace_id)
        self.assertNotIn("traceId", malformed)
        self.assertNotIn("spanId", malformed)

    def test_span_and_log_share_the_pull_request_trace_id(self):
        trace_id = emit.pr_trace_id("a/b", 1)
        with self.emitter.span("step", trace_id) as span_id:
            self.emitter.log("hello", "info", trace_id=trace_id, span_id=span_id)
        (record,) = self.log_records()
        path, body = _Receiver.posts[1]
        self.assertEqual(path, "/v1/traces")
        (span,) = body["resourceSpans"][0]["scopeSpans"][0]["spans"]
        self.assertEqual(span["traceId"], trace_id)
        self.assertEqual(record["traceId"], span["traceId"])

    def test_refused_post_spools_and_does_not_raise(self):
        self.server.shutdown()
        self.server.server_close()
        self.emitter.log("lost", "error")
        (payload,) = self.spooled("logs")
        self.assertIn("resourceLogs", payload)
        (path,) = self.spool.glob("logs-*.jsonl")
        self.assertRegex(path.name, r"^logs-\d{4}-\d{2}-\d{2}\.jsonl$")

    def test_slow_post_spools_within_the_timeout(self):
        _Receiver.delay = 1.0
        started = time.monotonic()
        with self.emitter.span("slow", emit.pr_trace_id("a/b", 1)):
            pass
        self.assertLess(time.monotonic() - started, 0.9)
        self.assertEqual(len(self.spooled("traces")), 1)

    def test_error_status_spools(self):
        _Receiver.status = 500
        self.emitter.log("x", "info")
        self.assertEqual(len(self.spooled("logs")), 1)

    def test_no_endpoint_spools(self):
        emit.Emitter("test-script", endpoint=None).log("x", "info")
        self.assertEqual(len(self.spooled("logs")), 1)

    def test_endpoint_comes_from_the_agent_otel_config(self):
        config = Path(os.environ["HOME"]) / "config/tbhbdev/config.toml"
        config.parent.mkdir(parents=True)
        config.write_text('[agent.otel]\nendpoint = "http://otlp.example.net:4318"\n')
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": str(config.parents[1])}):
            self.assertEqual(
                emit.Emitter("test-script").endpoint, "http://otlp.example.net:4318"
            )

    def test_replay_posts_the_spool_and_keeps_what_still_fails(self):
        offline = emit.Emitter("test-script", endpoint="http://127.0.0.1:9")
        offline.log("one", "info")
        offline.log("two", "info")
        self.assertEqual(len(self.spooled("logs")), 2)
        self.assertEqual(self.emitter.replay(), 2)
        self.assertEqual(len(_Receiver.posts), 2)
        self.assertEqual(list(self.spool.glob("*.jsonl")), [])
        offline.log("three", "info")
        self.assertEqual(offline.replay(), 0)
        self.assertEqual(len(self.spooled("logs")), 1)

    def test_replay_preserves_an_append_during_posting(self):
        offline = emit.Emitter("test-script", endpoint="http://127.0.0.1:9")
        offline.log("old", "info")
        offline.log("retry", "info")
        send = self.emitter._send

        def send_and_append(signal, line):
            record = _log_record(json.loads(line))
            if record["body"]["stringValue"] == "retry":
                return False
            offline.log("new", "info")
            return send(signal, line)

        with mock.patch.object(self.emitter, "_send", side_effect=send_and_append):
            self.assertEqual(self.emitter.replay(), 1)

        (posted,) = self.log_records()
        self.assertEqual(posted["body"]["stringValue"], "old")
        pending = [_log_record(payload)["body"] for payload in self.spooled("logs")]
        self.assertEqual(pending, [{"stringValue": "new"}, {"stringValue": "retry"}])

    def test_replay_restores_offline_payloads_in_order_and_cleans_up_claim(self):
        offline = emit.Emitter("test-script", endpoint="http://127.0.0.1:9")
        offline.log("one", "info")
        offline.log("two", "info")
        offline.log("three", "info")
        (path,) = self.spool.glob("*.jsonl")
        original = path.read_text()
        send = offline._send
        claims = []

        def send_while_claimed(signal, line):
            claims.extend(self.spool.glob(f"{path.name}.replay-*"))
            return send(signal, line)

        with mock.patch.object(offline, "_send", side_effect=send_while_claimed):
            self.assertEqual(offline.replay(), 0)

        self.assertEqual(path.read_text(), original)
        self.assertEqual(len(claims), 3)
        self.assertEqual(list(self.spool.glob("*.replay-*")), [])

    def test_traceparent_is_exported_to_the_environment(self):
        trace_id = emit.pr_trace_id("a/b", 1)
        with mock.patch.dict(os.environ, {}, clear=False):
            emit.export_traceparent(trace_id, "00f067aa0ba902b7")
            self.assertEqual(
                os.environ["TRACEPARENT"], f"00-{trace_id}-00f067aa0ba902b7-01"
            )


if __name__ == "__main__":
    unittest.main()
