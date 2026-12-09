# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Post one OTLP log record for a run from any process, with no Run object."""

import json
import os
import time
from typing import TYPE_CHECKING

import httpx2

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.support.json import JSON

_SEND_TIMEOUT_SECONDS = 0.25


def _string_attr(key: str, value: str) -> JSON:
    return {"key": key, "value": {"stringValue": value}}


def from_environment() -> tuple[str | None, dict[str, str]]:
    """The endpoint and the run keys the environment variables name.

    `OTEL_EXPORTER_OTLP_ENDPOINT` wins; `TBHB_TELEMETRY_ENDPOINT` is the
    fallback for a run, such as a Codex run, that has no OTEL endpoint variable.
    """
    endpoint = (
        os.environ.get("OTEL_EXPORTER_OTLP_ENDPOINT", "").strip()
        or os.environ.get("TBHB_TELEMETRY_ENDPOINT", "").strip()
        or None
    )
    pairs = os.environ.get("OTEL_RESOURCE_ATTRIBUTES", "").split(",")
    keys = dict(pair.split("=", 1) for pair in pairs if "=" in pair)
    return endpoint, keys


def send(endpoint: str | None, keys: Mapping[str, str], body: str) -> None:
    """Post BODY as one log record carrying KEYS as resource attributes.

    Nothing happens without an endpoint. A failed post is dropped: telemetry
    never delays or breaks the process that sends it.
    """
    if not endpoint:
        return
    now = str(time.time_ns())
    payload = {
        "resourceLogs": [
            {
                "resource": {
                    "attributes": [_string_attr(k, v) for k, v in keys.items()]
                },
                "scopeLogs": [
                    {
                        "logRecords": [
                            {
                                "timeUnixNano": now,
                                "observedTimeUnixNano": now,
                                "body": {"stringValue": body},
                            }
                        ]
                    }
                ],
            }
        ]
    }
    try:
        httpx2.post(
            f"{endpoint.removesuffix('/')}/v1/logs",
            content=json.dumps(payload).encode(),
            headers={"Content-Type": "application/json"},
            timeout=_SEND_TIMEOUT_SECONDS,
        ).raise_for_status()
    except httpx2.HTTPError, OSError:
        return
