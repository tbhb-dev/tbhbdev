"""Query Grafana, Mimir, alert rules, and telemetry receipts."""

from typing import TYPE_CHECKING
from urllib.parse import urlencode
lazy from collections.abc import Sequence

import yaml
from tbhbops.o11y import smoke_query as query

from tbhbops_cli.o11y.smoke.safety import require
from tbhbops_cli.o11y.smoke.transport import HTTP_OK, request

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbops.o11y.validate import Document

    from tbhbops_cli.o11y.smoke.runtime import Smoke

EVAL_TIMEOUT = 30
RULES_PATH = "/api/prometheus/grafana/api/v1/rules"


def get(run: Smoke, path: str, group: str) -> bytes:
    code, body = request(run, path)
    require(code == HTTP_OK, group + ": query-http")
    return body


def mimir(run: Smoke, expression: str) -> bytes:
    code, body = request(
        run,
        "/api/datasources/proxy/uid/mimir/api/v1/query?"
        + urlencode({"query": expression}),
    )
    return body if code == HTTP_OK else b""


def evaluate(
    run: Smoke, uid: str, threshold: int | None = None
) -> list[Document] | None:
    code, body = request(run, "/api/v1/provisioning/alert-rules/" + uid)
    if code != HTTP_OK:
        return None
    prepared = query.evaluation_request(body, threshold)
    if prepared is None:
        return None
    condition, data = prepared
    code, body = request(
        run, "/api/v1/eval", method="POST", data=data, timeout=EVAL_TIMEOUT
    )
    return query.evaluated(body, condition) if code == HTTP_OK else None


def fires(
    run: Smoke,
    uid: str,
    label: str,
    expected: Sequence[str | None],
) -> bool:
    return query.firing(evaluate(run, uid), label, expected)


def quiet(run: Smoke, uid: str) -> bool:
    return query.quiet(evaluate(run, uid))


def rule_titles(run: Smoke, source: Path, *, capacity: bool = False) -> tuple[str, ...]:
    rules = yaml.safe_load(
        run.fs.read_text(source / "config/grafana/provisioning/alerting/rules.yaml")
    )
    return tuple(
        r["title"]
        for g in rules["groups"]
        if not capacity or g["name"] == "agent-capacity"
        for r in g["rules"]
    )
