"""Export Antigravity run telemetry from the completed print stream."""

import json
import secrets
from contextlib import suppress
from typing import TYPE_CHECKING

import httpx2

from tbhbdev.support.json import as_dict, as_str

if TYPE_CHECKING:
    from typing import TextIO

    from tbhbdev.agent.run_host.state import Run
    from tbhbdev.support.json import Json

_TOKEN_ATTRIBUTES = {
    "input": "gen_ai.usage.input_tokens",
    "output": "gen_ai.usage.output_tokens",
    "thinking": "tbhb.agent.usage.thinking_tokens",
    "cache_read": "tbhb.agent.usage.cache_read_tokens",
    "total": "tbhb.agent.usage.total_tokens",
}
_REASONS = {reason: reason for reason in ("print_timeout", "interrupted", "error")}
_AGENT_ERROR = 3
_SEND_TIMEOUT = 0.25


def _read_result(events: TextIO) -> Json:
    events.seek(0)
    result: Json = {}
    for line in events:
        try:
            event = as_dict(json.loads(line))
        except ValueError, RecursionError:
            continue
        if (
            event is not None
            and event.get("event") == "result"
            and (item := as_dict(event.get("result"))) is not None
        ):
            result = item
    return result


def _attrs(values: Json) -> list[Json]:
    return [
        {
            "key": key,
            "value": {
                "stringValue" if isinstance(value, str) else "intValue": str(value)
            },
        }
        for key, value in values.items()
    ]


def error_type(result: Json, rc: int, *, has_response: bool) -> str:
    """Name a run failure using the process status and known result values."""
    reason = result.get("finished_reason")
    if reason == "print_timeout":
        return "print_timeout"
    failed = result.get("status", "SUCCESS") != "SUCCESS"
    if rc == _AGENT_ERROR or reason == "error" or failed:
        return "agent_error"
    if rc:
        return f"exit_{rc}"
    return "" if has_response else "no_output"


def _measurements(
    labels: Json, usage: dict[str, int], start: int, end: int
) -> list[Json]:
    timing = {
        "startTimeUnixNano": str(start),
        "timeUnixNano": str(end),
        "count": "1",
        "bucketCounts": ["1"],
    }
    tokens = [
        {
            **timing,
            "attributes": _attrs({**labels, "gen_ai.token.type": category}),
            "sum": usage[category],
        }
        for category in ("input", "output")
        if category in usage
    ]
    duration = {**timing, "attributes": _attrs(labels), "sum": (end - start) / 1e9}
    return [
        {
            "name": f"gen_ai.client.{name}",
            "unit": unit,
            "histogram": {"aggregationTemporality": 1, "dataPoints": points},
        }
        for name, unit, points in (
            ("token.usage", "{token}", tokens),
            ("operation.duration", "s", [duration]),
        )
        if points
    ]


def finish(  # noqa: PLR0913 -- The completed process and its captured output.
    run: Run,
    events: TextIO,
    out: TextIO,
    *,
    interval: tuple[int, int],
    rc: int,
    version: str,
) -> None:
    """Restore the printable response and send the allowlisted run signals."""
    result = _read_result(events)
    response = as_str(result.get("response"))
    if response is not None:
        out.write(response if response.endswith("\n") else response + "\n")
    out.flush()
    endpoint = run.settings.otel_endpoint
    if endpoint is None:
        return

    reported = as_dict(result.get("usage")) or {}
    usage = {
        category: value
        for category in _TOKEN_ATTRIBUTES
        if type(value := reported.get(f"{category}_tokens")) is int and value >= 0
    }
    labels: Json = {
        "gen_ai.operation.name": "invoke_agent",
        "gen_ai.request.model": run.request.model,
    }
    values: Json = {
        **labels,
        "process.exit.code": rc,
        "tbhb.run.id": run.files.name,
        **{_TOKEN_ATTRIBUTES[category]: value for category, value in usage.items()},
    }
    reason = result.get("finished_reason")
    if isinstance(reason, str):
        values["tbhb.agent.finished_reason"] = _REASONS.get(reason, "other")
    if type(turns := result.get("num_turns")) is int:
        values["tbhb.agent.turns"] = turns
    error = error_type(result, rc, has_response=response is not None)
    start, end = interval
    span: Json = {
        "name": "invoke_agent antigravity",
        "kind": 3,
        "traceId": secrets.token_hex(16),
        "spanId": secrets.token_hex(8),
        "startTimeUnixNano": str(start),
        "endTimeUnixNano": str(end),
    }
    if error:
        values["error.type"] = error
        span["status"] = {"code": 2}
    span["attributes"] = _attrs(values)
    resource_values: Json = {
        "service.name": "antigravity",
        "service.namespace": "agents",
        "host.name": run.host.name,
        "tbhb.account": run.request.account,
        "service.version": version,
        "deployment.environment.name": "lab",
        "telemetry.sdk.name": "tbhbdev-agy-record",
    }
    resource = {"attributes": _attrs(resource_values)}
    traces = {"resource": resource, "scopeSpans": [{"spans": [span]}]}
    metrics = {
        "resource": resource,
        "scopeMetrics": [{"metrics": _measurements(labels, usage, start, end)}],
    }
    for signal, payload in (
        ("traces", {"resourceSpans": [traces]}),
        ("metrics", {"resourceMetrics": [metrics]}),
    ):
        with suppress(httpx2.HTTPError, OSError):
            httpx2.post(
                f"{endpoint.rstrip('/')}/v1/{signal}",
                json=payload,
                timeout=_SEND_TIMEOUT,
            ).raise_for_status()
