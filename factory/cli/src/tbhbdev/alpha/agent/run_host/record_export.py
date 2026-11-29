"""Append run index records locally and export them over OTLP/HTTP."""

import json
import time
from typing import TYPE_CHECKING

import httpx2

from tbhbdev.alpha.agent import runfiles

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.alpha.agent.run_host.state import Run

_SERVICE_NAME = "tbhbdev-run-host"
_SEND_TIMEOUT_SECONDS = 0.25
_EXPORT_FAILURE_LOG = "run record telemetry export failed\n"
FAILURES = (httpx2.HTTPError, OSError)


def _string_attr(key: str, value: str) -> dict[str, object]:
    return {"key": key, "value": {"stringValue": value}}


def _sanitize(entry: dict[str, object]) -> dict[str, object]:
    exported = dict(entry)
    tail = exported.pop("error_tail", None)
    if isinstance(tail, list):
        exported["error_tail_bytes"] = len("\n".join(map(str, tail)).encode())
    return exported


def _payload(resource: Mapping[str, str], entry: dict[str, object]) -> bytes:
    exit_code = entry.get("exit_code")
    kind = "start" if exit_code is None else "end"
    attributes = [_string_attr("tbhb.record", kind)]
    if exit_code is not None:
        attributes.append(
            {"key": "process.exit.code", "value": {"intValue": str(exit_code)}}
        )
    now = str(time.time_ns())
    body = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [
                        _string_attr("service.name", _SERVICE_NAME),
                        *(_string_attr(k, v) for k, v in resource.items()),
                    ]
                },
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": now,
                                "observedTimeUnixNano": now,
                                "body": {"stringValue": json.dumps(_sanitize(entry))},
                                "attributes": attributes,
                            }
                        ]
                    }
                ],
            }
        ]
    }
    return json.dumps(body).encode()


def send(endpoint: str, resource: Mapping[str, str], entry: dict[str, object]) -> None:
    """Post ENTRY to ENDPOINT without a run; RESOURCE names its host, account, run.

    Raises:
        FAILURES: The collector is unreachable, slow, or refuses the record.
    """
    response = httpx2.post(
        f"{endpoint.removesuffix('/')}/v1/logs",
        content=_payload(resource, entry),
        headers={"Content-Type": "application/json"},
        timeout=_SEND_TIMEOUT_SECONDS,
    )
    response.raise_for_status()


def append(run: Run, entry: dict[str, object]) -> None:
    """Append ENTRY to the run index and export a redacted copy if configured."""
    entry = runfiles.canonical_record(entry)
    runfiles.append(run.files.root, entry)
    endpoint = run.settings.otel_endpoint
    if endpoint is None:
        return
    resource = {
        "host.name": run.host.name,
        "tbhb.account": run.request.account,
        "tbhb.run.id": run.files.name,
    }
    try:
        send(endpoint, resource, entry)
    except FAILURES:
        run.files.write("log", _EXPORT_FAILURE_LOG)
