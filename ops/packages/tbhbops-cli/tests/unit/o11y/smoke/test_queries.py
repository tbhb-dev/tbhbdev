"""Smoke Grafana and Mimir queries."""

import pytest
from tbhbops_cli.o11y.http import BodyTooLargeError, TransportError
from tbhbops_cli.o11y.smoke import capacity as cap
from tbhbops_cli.o11y.smoke import (
    monitoring,
    queries,
    safety,
    transport,
)
from tbhbops_cli.testing.grafana_fixture import packed
from tbhbops_cli.testing.metrics_fixture import (
    DASHBOARD,
    HEALTH,
    RULES,
    frame,
    table_frames,
    windows,
)
from tbhbops_cli.testing.stack_fixture import instance_c


@pytest.mark.parametrize(
    "answer", [(500, b"private"), TransportError("private"), BodyTooLargeError()]
)
def test_query_failure_boundaries(answer: tuple[int, bytes] | Exception) -> None:
    _, _, http, run = instance_c()
    http.overrides["/query"] = answer
    assert transport.request(run, "/query") == (
        (0, b"") if isinstance(answer, Exception) else answer
    )
    with pytest.raises(safety.SmokeError, match=r"^fixture: query-http$"):
        queries.get(run, "/query", "fixture")
    http.overrides = {"/api/v1/query": answer}
    assert queries.mimir(run, "test") == b""
    assert http.calls[-1][1].endswith("query=test")
    http.overrides = {"/alert-rules/": answer}
    assert queries.evaluate(run, "o11y-disk-low") is None
    http.overrides = {"/api/dashboards/": answer}
    assert monitoring.panel(run, "test") is None
    assert cap.panel(run, "Live windows", 1000) is None


def test_invalid_eval_and_panel_data() -> None:
    _, _, http, run = instance_c()
    http.overrides["/alert-rules/"] = (200, b"null")
    assert queries.evaluate(run, "o11y-disk-low") is None
    http.overrides = {"/api/v1/eval": (500, b"private")}
    assert queries.evaluate(run, "o11y-disk-low") is None
    http.overrides = {"/api/dashboards/": (200, b"null")}
    assert monitoring.panel(run, "test") is None
    assert cap.panel(run, "Live windows", 1000) is None
    http.overrides = {"/api/ds/query": (500, b"private")}
    assert cap.panel(run, "Live windows", 1000) is None


def test_failed_http_with_valid_bodies_never_evaluates() -> None:
    _, _, http, run = instance_c()
    definition = next(
        r for g in RULES["groups"] for r in g["rules"] if r["uid"] == "o11y-disk-low"
    )
    http.overrides["/alert-rules/"] = (500, packed(definition))
    assert queries.evaluate(run, "o11y-disk-low") is None
    assert not any(url.endswith("/api/v1/eval") for _, url, _, _, _ in http.calls)
    http.overrides = {
        "/api/v1/eval": (
            500,
            packed({"results": {"C": {"status": 200, "frames": [frame({}, [0])]}}}),
        )
    }
    assert queries.evaluate(run, "o11y-disk-low") is None
    http.overrides = {
        "/api/dashboards/uid/o11y-health": (500, packed({"dashboard": HEALTH}))
    }
    assert monitoring.panel(run, "Up: o11y/tempo") is None
    http.overrides = {
        "/api/dashboards/uid/o11y-agents-capacity": (
            500,
            packed({"dashboard": DASHBOARD}),
        )
    }
    assert cap.panel(run, "Live windows", 1000) is None
    http.overrides = {"/api/ds/query": (500, table_frames(windows()))}
    assert cap.panel(run, "Live windows", 1000) is None
