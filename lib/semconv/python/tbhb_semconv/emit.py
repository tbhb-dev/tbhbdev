# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Post spans and log records to an OpenTelemetry receiver, standard library only.

A post that fails or takes longer than 0.25 seconds never raises: the payload is
appended to a spool file and `Emitter.replay` posts it later.
"""

import contextlib
import datetime
import hashlib
import json
import os
import re
import secrets
import socket
import time
import tomllib
import urllib.request
from collections.abc import Iterator, Mapping
from pathlib import Path

from tbhb_semconv import allowlist, attributes, version

TIMEOUT_SECONDS = 0.25
_SEVERITY_NUMBERS = {"info": 9, "warn": 13, "error": 17, "fatal": 21}
_PATHS = {"traces": "/v1/traces", "logs": "/v1/logs"}
_SCOPE = {"name": "tbhb_semconv.emit"}
_TRACEPARENT = re.compile(r"00-([0-9a-fA-F]{32})-([0-9a-fA-F]{16})-[0-9a-fA-F]{2}")


def pr_trace_id(repo: str, number: int) -> str:
    """Return the trace id of a pull request: 16 bytes of the hash, as hex."""
    digest = hashlib.sha256(f"tbhb.pr\0{repo}\0{number}".encode()).digest()
    return digest[:16].hex()


def export_traceparent(trace_id: str, span_id: str) -> None:
    """Set TRACEPARENT so child processes join the trace."""
    os.environ["TRACEPARENT"] = f"00-{trace_id}-{span_id}-01"


def _value(value: object) -> dict[str, object]:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


def _pairs(items: Mapping[str, object]) -> list[dict[str, object]]:
    return [{"key": key, "value": _value(value)} for key, value in items.items()]


def _allowed(items: Mapping[str, object] | None) -> list[dict[str, object]]:
    kept = {k: v for k, v in (items or {}).items() if k in allowlist.ATTRIBUTES}
    return _pairs(kept)


def _configured_endpoint() -> str | None:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    try:
        text = (Path(base) / "tbhbdev" / "config.toml").read_text()
        return tomllib.loads(text)["agent"]["otel"]["endpoint"]
    except OSError, tomllib.TOMLDecodeError, KeyError, TypeError:
        return None


class Emitter:
    """Posts the records of one script, named by `service_name`."""

    def __init__(self, service_name: str, endpoint: str | None = None) -> None:
        self.endpoint = endpoint or _configured_endpoint()
        self._resource = {
            "attributes": _pairs(
                {
                    attributes.SERVICE_NAME: service_name,
                    attributes.SERVICE_NAMESPACE: "tbhb",
                    attributes.HOST_NAME: socket.gethostname(),
                    "tbhb.schema.version": version.SCHEMA_VERSION,
                }
            )
        }

    @contextlib.contextmanager
    def span(
        self,
        name: str,
        trace_id: str,
        span_attributes: Mapping[str, object] | None = None,
    ) -> Iterator[str]:
        """Post a span around the block, and yield its id. An error is reraised."""
        span_id = secrets.token_hex(8)
        start = time.time_ns()
        found = dict(span_attributes or {})
        status = {"code": 1}
        try:
            yield span_id
        except BaseException as error:
            found[attributes.ERROR_TYPE] = type(error).__name__
            status = {"code": 2}
            raise
        finally:
            span = {
                "traceId": trace_id,
                "spanId": span_id,
                "name": name,
                "kind": 1,
                "startTimeUnixNano": str(start),
                "endTimeUnixNano": str(time.time_ns()),
                "attributes": _allowed(found),
                "status": status,
            }
            self._post(
                "traces",
                {
                    "resourceSpans": [
                        {
                            "resource": self._resource,
                            "scopeSpans": [{"scope": _SCOPE, "spans": [span]}],
                        }
                    ]
                },
            )

    def log(
        self,
        body: str,
        severity: str,
        record_attributes: Mapping[str, object] | None = None,
        event_name: str | None = None,
        *,
        trace_id: str | None = None,
        span_id: str | None = None,
    ) -> None:
        """Post one log record at `severity`: info, warn, error or fatal."""
        record: dict[str, object] = {
            "timeUnixNano": str(time.time_ns()),
            "severityNumber": _SEVERITY_NUMBERS[severity],
            "severityText": severity.upper(),
            "body": {"stringValue": body},
            "attributes": _allowed(record_attributes),
        }
        if event_name:
            record["eventName"] = event_name
        if trace_id is None:
            parent = _TRACEPARENT.fullmatch(os.environ.get("TRACEPARENT", ""))
            if parent:
                trace_id = parent[1]
                if span_id is None:
                    span_id = parent[2]
        if trace_id is not None:
            record["traceId"] = trace_id
        if span_id is not None:
            record["spanId"] = span_id
        self._post(
            "logs",
            {
                "resourceLogs": [
                    {
                        "resource": self._resource,
                        "scopeLogs": [{"scope": _SCOPE, "logRecords": [record]}],
                    }
                ]
            },
        )

    def fault(
        self,
        fault_type: str,
        detector: str,
        response: str,
        severity: str = "error",
        *,
        trace_id: str | None = None,
        span_id: str | None = None,
    ) -> None:
        """Post one `tbhb.fault` record that sets `tbhb.fault.type` and `error.type`."""
        self.log(
            f"{detector}: {response}",
            severity,
            {
                attributes.TBHB_FAULT_TYPE: fault_type,
                attributes.ERROR_TYPE: fault_type,
            },
            event_name="tbhb.fault",
            trace_id=trace_id,
            span_id=span_id,
        )

    def replay(self) -> int:
        """Post each spooled payload; keep the ones that fail. Return the count posted."""
        posted = 0
        for path in sorted(_spool_dir().glob("*.jsonl")):
            signal = path.name.split("-", 1)[0]
            if signal not in _PATHS:
                continue
            claimed = path.with_name(f"{path.name}.replay-{secrets.token_hex(8)}")
            with contextlib.suppress(OSError):
                os.replace(path, claimed)
                kept = []
                for line in claimed.read_text().splitlines():
                    if self._send(signal, line):
                        posted += 1
                    else:
                        kept.append(line)
                if kept:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    with path.open("a") as spool:
                        spool.writelines(line + "\n" for line in kept)
                claimed.unlink()
        return posted

    def _send(self, signal: str, payload: str) -> bool:
        if not self.endpoint:
            return False
        request = urllib.request.Request(
            self.endpoint.rstrip("/") + _PATHS[signal],
            data=payload.encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):
                return True
        except OSError, ValueError:
            return False

    def _post(self, signal: str, payload: dict[str, object]) -> None:
        line = json.dumps(payload, separators=(",", ":"))
        if self._send(signal, line):
            return
        today = datetime.datetime.now(datetime.UTC).date().isoformat()
        path = _spool_dir() / f"{signal}-{today}.jsonl"
        with contextlib.suppress(OSError):
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a") as spool:
                spool.write(line + "\n")


def _spool_dir() -> Path:
    return Path.home() / ".local/state/tbhb/telemetry/spool"
