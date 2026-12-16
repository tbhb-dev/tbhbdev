"""Append run index records locally and export them over OTLP/HTTP."""

import dataclasses
import json
import time
from contextlib import suppress
from typing import TYPE_CHECKING

import httpx2

from tbhbdev.agent import runfiles
from tbhbdev.agent.decisions import runfiles_names
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.run_host import end_record, usage_slices
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Mapping
    from pathlib import Path

    from tbhbdev.agent.run_host.state import Run

_SERVICE_NAME = "tbhbdev-run-host"
_SEND_TIMEOUT_SECONDS = 0.25
_RECEIPT_LIMIT = 1024 * 1024
_EXPORT_FAILURE_LOG = "run record telemetry export failed\n"


def _string_attr(key: str, value: str) -> JSON:
    return {"key": key, "value": {"stringValue": value}}


def _attr(key: str, value: object) -> JSON:
    match value:
        case bool():
            return {"key": key, "value": {"boolValue": value}}
        case float():
            return {"key": key, "value": {"doubleValue": value}}
        case _:
            return _string_attr(key, str(value))


def _sanitize(entry: JSON) -> JSON:
    exported = dict(entry)
    tail = exported.pop("error_tail", None)
    if isinstance(tail, list):
        exported["error_tail_bytes"] = len("\n".join(map(str, tail)).encode())
    return exported


def _payload(
    resource: Mapping[str, str],
    entry: JSON,
    own_end: Mapping[str, str | bool | float],
) -> bytes:
    exit_code = entry.get("exit_code")
    kind = "start" if exit_code is None else "end"
    attributes = [_string_attr("tbhb.record", kind)]
    if exit_code is not None:
        attributes.append(
            {"key": "process.exit.code", "value": {"intValue": str(exit_code)}}
        )
    attributes += (_attr(key, value) for key, value in own_end.items())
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


def _send(
    endpoint: str,
    resource: Mapping[str, str],
    entry: JSON,
    own_end: Mapping[str, str | bool | float],
) -> None:
    response = httpx2.post(
        f"{endpoint.removesuffix('/')}/v1/logs",
        content=_payload(resource, entry, own_end),
        headers={"Content-Type": "application/json"},
        timeout=_SEND_TIMEOUT_SECONDS,
    )
    response.raise_for_status()


def append(run: Run, entry: JSON) -> None:
    """Append ENTRY to the run index and export a redacted copy if configured.

    An ended run's copy also carries the end record attributes, which only the
    run itself writes.
    """
    entry = runfiles.canonical_record(entry)
    runfiles.append(run.files.root, entry)
    endpoint = run.settings.otel_endpoint
    if endpoint is None:
        return
    resource = {
        "host.name": run.host.name,
        "tbhb.account": run.request.account,
        "tbhb.run.id": run.files.name,
        "tbhb.run.profile": run.request.profile.value,
    }
    own_end = (
        {} if entry.get("exit_code") is None else end_record.attributes(run, entry)
    )
    try:
        _send(endpoint, resource, entry, own_end)
    except httpx2.HTTPError, OSError:
        run.files.write("log", _EXPORT_FAILURE_LOG)


def read_usage_slices(root: Path, run_id: str, account: str) -> list[JSON]:
    """Read `<run>.provider-usage.json` and return serialized account usage slices."""
    receipt = ""
    with suppress(OSError, Invalid, UnicodeError):
        receipt = runfiles.read_owned(
            root / f"{run_id}{runfiles_names.PROVIDER_USAGE}",
            _RECEIPT_LIMIT,
            "provider usage receipt",
        )
    slices = usage_slices.from_receipt(run_id, account, receipt)
    return [dict(dataclasses.asdict(item)) for item in slices]


def append_ended(root: Path, endpoint: str | None, entry: JSON) -> None:
    """Append ENTRY to the index in ROOT and export it to ENDPOINT, if set.

    The sweep has no run, so the entry's own host, account, and run name stand in.
    A failed send is dropped: the entry is already in the local index.
    """
    if (
        "usage_slices" not in entry
        and isinstance(run_id := entry.get("run"), str)
        and run_id
        and isinstance(account := entry.get("account"), str)
        and account
    ):
        entry = {**entry, "usage_slices": read_usage_slices(root, run_id, account)}
    runfiles.append(root, entry)
    if endpoint is None:
        return
    resource = {
        "host.name": str(entry["host"]),
        "tbhb.account": str(entry["account"]),
        "tbhb.run.id": str(entry["run"]),
    }
    with suppress(httpx2.HTTPError, OSError):
        _send(endpoint, resource, entry, {})
