# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Post spans and log records to an OpenTelemetry endpoint, standard library only.

A post that fails or runs past the timeout never raises. It is appended to
`~/.local/state/tbhb/telemetry/spool/<signal>-<date>.jsonl` and `replay()` posts
it again. With no `[agent.otel] endpoint` in the config file nothing is posted
or spooled.
"""

import hashlib
import http.client
import json
import os
import re
import secrets
import socket
import time
import tomllib
import urllib.request
from datetime import date
from pathlib import Path

from tbhb_semconv import allowlist, faults, version

TIMEOUT_SECONDS = 0.25

_SEVERITY_NUMBERS = {"info": 9, "warn": 13, "error": 17, "fatal": 21}

# The types whose model severity is not `warn`.
_FATAL = frozenset(
    {
        faults.SANDBOX_PLACEMENT_CREDENTIAL_REACH,
        faults.SANDBOX_CONFIG_FROM_BRANCH,
        faults.SANDBOX_CREDENTIAL_OVER_SCOPED,
        faults.SANDBOX_TOKEN_OUT_OF_ROUND,
        faults.SANDBOX_AGENT_CREDENTIAL,
        faults.SANDBOX_SECRET_FOUND,
        faults.AUTHOR_PUSH_PROTECTION,
        faults.AUTHOR_SECRET_STAGED,
        faults.CONTENT_SECRET,
        faults.REVIEW_BOT_APPROVAL_TIER,
    }
)

_ERROR = frozenset(
    {
        faults.SANDBOX_LOST,
        faults.SANDBOX_CAPABILITY_OVER_PROFILE,
        faults.SANDBOX_HOOKS_TAMPERED,
        faults.SANDBOX_WRITE_OUTSIDE,
        faults.SANDBOX_READ_OUTSIDE,
        faults.SANDBOX_EXEC_DISALLOWED,
        faults.SANDBOX_EGRESS_DIRECT,
        faults.SANDBOX_EGRESS_UNLISTED,
        faults.SANDBOX_EGRESS_POLICY_VIOLATION,
        faults.SANDBOX_EGRESS_ANOMALY,
        faults.SANDBOX_ROUND_ESCALATED,
        faults.AUTHOR_CI_FIX_BUDGET_SPENT,
        faults.AUTHOR_GUARD_CONFIG_TOUCHED,
        faults.AUTHOR_TESTS_REMOVED,
        faults.AUTHOR_CI_FIX_ROUNDS_EXCEEDED,
        faults.FIX_LOOP_STUCK,
        faults.FIX_TEST_MODIFIED,
        faults.FIX_HISTORY_REWRITTEN,
        faults.CONTENT_INVALID_AFTER_RETRY,
        faults.REVIEW_ORCHESTRATOR_STALLED,
        faults.REVIEW_REVIEWER_WROTE,
        faults.REVIEW_NOT_CONVERGING,
        faults.REVIEW_ROUNDS_EXCEEDED,
        faults.QUEUE_EJECTED_REPEATEDLY,
        faults.WATCH_MAIN_BROKEN,
        faults.RUN_NO_COMMIT,
        faults.LAUNCH_CONTRACT_MISMATCH,
        faults.REVIEW_VERDICT_MISSING,
        faults.AUTHOR_PR_NOT_OPENED,
        faults.RUN_HARNESS_FAILED,
        faults.LAUNCH_USAGE,
        faults.LOOP_LAUNCH_REFUSED_TWICE,
        faults.LOOP_ADVANCE_FAILED,
        faults.LOOP_SPAWN_FAILED,
        faults.LOOP_EVENT_WRITE_FAILED,
        faults.LOOP_WATCHER_SELF,
    }
)

_INFO = frozenset(
    {
        faults.AUTHOR_COMMIT_HOOK_AUTOFIXED,
        faults.AUTHOR_RUN_SUPERSEDED,
        faults.AUTHOR_CI_RESULT_SUPERSEDED,
        faults.FIX_HEAD_MOVED,
        faults.REVIEW_HEAD_MOVED,
        faults.LOOP_LOCK_GATED,
        faults.LOOP_BRANCH_BEHIND,
    }
)

_SIGNAL_PATHS = {"traces": "/v1/traces", "logs": "/v1/logs"}
_TRACEPARENT = re.compile(r"00-([0-9a-fA-F]{32})-([0-9a-fA-F]{16})-[0-9a-fA-F]{2}")


def pr_trace_id(repo: str, number: int) -> str:
    """Return the trace id of a pull request, as 32 hex digits.

    It is the first 16 bytes of the SHA-256 of `tbhb.pr\\0<owner>/<repo>\\0<number>`.
    """
    digest = hashlib.sha256(f"tbhb.pr\0{repo}\0{number}".encode()).digest()
    return digest[:16].hex()


def fault_severity(fault_type: str) -> str:
    """Return the model severity of a fault type."""
    if fault_type in _FATAL:
        return "fatal"
    if fault_type in _ERROR:
        return "error"
    return "info" if fault_type in _INFO else "warn"


def export_traceparent(trace_id: str, span_id: str) -> None:
    """Set `TRACEPARENT` so a child process joins this trace."""
    os.environ["TRACEPARENT"] = f"00-{trace_id}-{span_id}-01"


def _endpoint() -> str | None:
    base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    try:
        config = tomllib.loads((Path(base) / "tbhbdev" / "config.toml").read_text())
        endpoint = config["agent"]["otel"]["endpoint"]
    except OSError, ValueError, KeyError, TypeError:
        return None
    return endpoint.rstrip("/") if isinstance(endpoint, str) else None


def _value(value: object) -> dict:
    if isinstance(value, bool):
        return {"boolValue": value}
    if isinstance(value, int):
        return {"intValue": str(value)}
    if isinstance(value, float):
        return {"doubleValue": value}
    return {"stringValue": str(value)}


def _attributes(
    attributes: dict[str, object], *, allowed_only: bool = True
) -> list[dict]:
    return [
        {"key": key, "value": _value(value)}
        for key, value in attributes.items()
        if key in allowlist.ATTRIBUTES or not allowed_only
    ]


def _resource() -> dict:
    """Return the resource, whose keys are fixed and so skip the allowlist."""
    return {
        "attributes": _attributes(
            {
                "service.name": "tbhb-agent-loop",
                "service.namespace": "tbhb",
                "host.name": socket.gethostname(),
                "tbhb.schema.version": version.SCHEMA_VERSION,
            },
            allowed_only=False,
        )
    }


def _post(endpoint: str, signal: str, body: bytes) -> bool:
    request = urllib.request.Request(
        endpoint + _SIGNAL_PATHS[signal],
        data=body,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS):
            return True
    except OSError, http.client.HTTPException:
        return False


def _spool_dir() -> Path:
    return Path.home() / ".local/state/tbhb/telemetry/spool"


def _send(signal: str, payload: dict) -> None:
    endpoint = _endpoint()
    if endpoint is None:
        return
    body = json.dumps(payload, separators=(",", ":")).encode()
    if _post(endpoint, signal, body):
        return
    try:
        spool = _spool_dir()
        spool.mkdir(parents=True, exist_ok=True)
        with (spool / f"{signal}-{date.today().isoformat()}.jsonl").open("ab") as out:
            out.write(body + b"\n")
    except OSError:
        pass


def span(
    name: str,
    trace_id: str,
    start_ns: int,
    end_ns: int,
    attributes: dict[str, object],
    parent_span_id: str | None = None,
) -> str:
    """Post one finished span and return its span id."""
    span_id = secrets.token_hex(8)
    record = {
        "traceId": trace_id,
        "spanId": span_id,
        "name": name,
        "kind": 1,
        "startTimeUnixNano": str(start_ns),
        "endTimeUnixNano": str(end_ns),
        "attributes": _attributes(attributes),
    }
    if parent_span_id:
        record["parentSpanId"] = parent_span_id
    scope = {"scope": {"name": "tbhb_semconv.emit"}, "spans": [record]}
    _send(
        "traces", {"resourceSpans": [{"resource": _resource(), "scopeSpans": [scope]}]}
    )
    return span_id


def log(
    body: str,
    severity: str,
    attributes: dict[str, object],
    trace_id: str | None = None,
    event_name: str | None = None,
    span_id: str | None = None,
) -> None:
    """Post one log record; SEVERITY is `info`, `warn`, `error` or `fatal`.

    With no TRACE_ID the record joins the trace in `TRACEPARENT`, if it is valid,
    and takes its span id unless SPAN_ID is given.
    """
    record = {
        "timeUnixNano": str(time.time_ns()),
        "severityNumber": _SEVERITY_NUMBERS[severity],
        "severityText": severity.upper(),
        "body": {"stringValue": body},
        "attributes": _attributes(attributes),
    }
    if not trace_id:
        parent = _TRACEPARENT.fullmatch(os.environ.get("TRACEPARENT", ""))
        if parent:
            trace_id = parent[1]
            span_id = span_id or parent[2]
    if trace_id:
        record["traceId"] = trace_id
    if span_id:
        record["spanId"] = span_id
    if event_name:
        record["eventName"] = event_name
    scope = {"scope": {"name": "tbhb_semconv.emit"}, "logRecords": [record]}
    _send("logs", {"resourceLogs": [{"resource": _resource(), "scopeLogs": [scope]}]})


def fault(
    fault_type: str,
    detector: str,
    response: str,
    trace_id: str | None = None,
    span_id: str | None = None,
) -> None:
    """Post one `tbhb.fault` record at the severity of FAULT_TYPE."""
    log(
        f"{fault_type}: detector={detector} response={response}",
        fault_severity(fault_type),
        {"tbhb.fault.type": fault_type, "error.type": fault_type},
        trace_id,
        "tbhb.fault",
        span_id,
    )


def replay() -> int:
    """Post the spooled records again, keep the ones that fail, and return the sent count.

    A file is renamed aside before it is read, so a record another run appends
    meanwhile lands in a new file and is never rewritten or removed here.
    """
    endpoint = _endpoint()
    sent = 0
    if endpoint is None:
        return sent
    try:
        files = sorted(_spool_dir().glob("*.jsonl"))
    except OSError:
        return sent
    for path in files:
        signal = path.name.split("-", 1)[0]
        if signal not in _SIGNAL_PATHS:
            continue
        claimed = path.with_name(f"{path.name}.replay-{secrets.token_hex(8)}")
        try:
            os.replace(path, claimed)
            data = claimed.read_bytes()
            lines = data.splitlines()
            kept = [line for line in lines if not _post(endpoint, signal, line)]
            sent += len(lines) - len(kept)
            # An appender that opened the file before the rename writes here.
            late = claimed.read_bytes()[len(data) :].splitlines()
            kept += [line for line in late if line]
            if kept:
                with path.open("ab") as spool:
                    spool.write(b"\n".join(kept) + b"\n")
            claimed.unlink()
        except OSError:
            continue
    return sent
