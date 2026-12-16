"""Query Mimir for Antigravity quota usage before launch."""

import http
import http.client
import json
import os
import sys
import time
import urllib.parse
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from tbhbdev.agent.model import Harness, Invalid, RunRequest
from tbhbdev.support.timestamps import utc_z
lazy from tbhbdev.support.json import JSON

AGY_UTILIZATION_LIMIT = 0.97
AGY_STALE_SECONDS = 1800
AGY_QUERY_TIMEOUT_SECONDS = 5


@dataclass(frozen=True)
class AgyWindow:
    """One Antigravity quota window reading from the usage source."""

    window: str
    bucket: str
    utilization: float
    reset_time: float | None
    sample_time: float
    freshness: str = "fresh"


def _mimir_get(base_url: str, query: str) -> str:
    """Send an instant-query GET to Mimir `/api/v1/query` and return the body."""
    scheme, sep, rest = base_url.rstrip("/").partition("://")
    if not sep or scheme not in {"http", "https"} or not rest:
        message = f"invalid mimir URL: {base_url!r}"
        raise ValueError(message)
    host_port, _, prefix = rest.partition("/")
    encoded = urllib.parse.quote(query, safe="-_.~")
    path = (f"/{prefix}" if prefix else "") + "/api/v1/query?query=" + encoded
    conn_cls = (
        http.client.HTTPSConnection if scheme == "https" else http.client.HTTPConnection
    )
    conn = conn_cls(host_port, timeout=AGY_QUERY_TIMEOUT_SECONDS)
    try:
        conn.request("GET", path)
        resp = conn.getresponse()
        body = resp.read().decode()
    except (OSError, http.client.HTTPException, UnicodeDecodeError) as exc:
        message = f"mimir query failed: {exc}"
        raise OSError(message) from exc
    finally:
        conn.close()
    if resp.status != http.HTTPStatus.OK:
        message = f"mimir returned HTTP {resp.status}"
        raise OSError(message)
    return body


def _mimir_rows(body: str) -> list[tuple[dict[str, str], float, float]]:
    """Parse a Mimir instant-query JSON body into `(labels, sample_time, value)`."""
    payload: object = json.loads(body)
    if not isinstance(payload, dict) or payload.get("status") != "success":
        message = "mimir query did not succeed"
        raise ValueError(message)
    data: object = payload.get("data")
    results: object = data.get("result") if isinstance(data, dict) else None
    if not isinstance(results, list):
        message = "mimir response missing result list"
        raise OSError(message)
    rows: list[tuple[dict[str, str], float, float]] = []
    for entry in cast("list[JSON]", results):
        metric = cast("dict[object, object]", entry["metric"])
        ts, raw = cast("list[float | str]", entry["value"])
        labels = {str(k): str(v) for k, v in metric.items()}
        rows.append((labels, float(ts), float(raw)))
    return rows


def _query_mimir(
    base_url: str, query: str
) -> list[tuple[dict[str, str], float, float]]:
    """Query Mimir `/api/v1/query` and return `(labels, sample_time, value)` rows."""
    return _mimir_rows(_mimir_get(base_url, query))


def read_agy_usage(source: str) -> tuple[AgyWindow, ...]:
    """Read Antigravity quota windows for the capacity source from Mimir."""
    base_url = os.environ.get("TBHB_MIMIR_URL", "").strip()
    if not base_url:
        message = "TBHB_MIMIR_URL is not set"
        raise OSError(message)
    selector = f'agent_plan_vendor="google",agent_account="{source}"'
    util_rows = _query_mimir(
        base_url, f"agent_capacity_window_utilization_ratio{{{selector}}}"
    )
    reset_rows = _query_mimir(
        base_url, f"agent_capacity_window_reset_time_seconds{{{selector}}}"
    )
    resets = {
        (labels.get("agent_plan_window", ""), labels.get("agent_plan_bucket", "")): val
        for labels, _ts, val in reset_rows
    }
    windows: list[AgyWindow] = []
    for labels, sample_time, utilization in util_rows:
        window = labels.get("agent_plan_window", "")
        bucket = labels.get("agent_plan_bucket", "")
        windows.append(
            AgyWindow(
                window=window,
                bucket=bucket,
                utilization=utilization,
                reset_time=resets.get((window, bucket)),
                sample_time=sample_time,
                freshness=labels.get("agent_capacity_freshness", "fresh"),
            )
        )
    return tuple(windows)


def _refused_reset(window: AgyWindow, now: float) -> float | None:
    if window.bucket != "gemini":
        return None
    if window.freshness != "fresh" or now - window.sample_time > AGY_STALE_SECONDS:
        return None
    if window.reset_time is None or window.reset_time <= now:
        return None
    return window.reset_time if window.utilization >= AGY_UTILIZATION_LIMIT else None


def check_agy_usage(source: str) -> None:
    """Refuse an agy launch at 97% of the capacity source's fresh Gemini quota."""
    try:
        windows = read_agy_usage(source)
    except (OSError, ValueError) as exc:
        print(
            f"warning: agy usage source unreadable: {exc}; launching anyway",
            file=sys.stderr,
        )
        return
    current = time.time()
    for window in windows:
        reset_time = _refused_reset(window, current)
        if reset_time is not None:
            reset = utc_z(datetime.fromtimestamp(reset_time, tz=UTC))
            message = (
                f"agy capacity source {source!r} {window.window} window at "
                f"{window.utilization:.2f} (limit {AGY_UTILIZATION_LIMIT:.2f}); "
                f"resets {reset}"
            )
            raise Invalid(message)


def check_launch_usage(run: RunRequest) -> None:
    """Check provider usage limits for a launch request when applicable."""
    if run.harness is Harness.AGY:
        check_agy_usage(run.account)
