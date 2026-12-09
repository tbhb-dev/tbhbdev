"""Check the Antigravity run record and the fields sent to the collector."""

import io
import json
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import httpx2
import pytest

from tbhbdev.agent.run_host import agy

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

FIXTURES = Path(__file__).parents[3] / "data" / "agy"
MARKER = "marker-secret-must-stay-local"


def run_at(endpoint: str | None) -> agy.Run:
    return cast(
        "agy.Run",
        SimpleNamespace(
            settings=SimpleNamespace(otel_endpoint=endpoint),
            request=SimpleNamespace(account="example", model="gemini-4-argon-high"),
            host=SimpleNamespace(name="example"),
            files=SimpleNamespace(name="example"),
        ),
    )


@pytest.fixture
def collector(mocker: MockerFixture) -> list[httpx2.Request]:
    sent: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(503 if request.url.path.endswith("/traces") else 200)

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    mocker.patch.object(httpx2, "post", autospec=True, side_effect=client.post)
    return sent


@pytest.mark.parametrize("fixture", ["plain", "file"])
def test_run_record(collector: list[httpx2.Request], fixture: str) -> None:
    run = run_at("http://collector:4318/")
    out = io.StringIO()
    with (FIXTURES / f"{fixture}.jsonl").open() as events:
        agy.finish(run, events, out, interval=(1, 1_000_000_001), rc=0, version="1.5.8")

    assert [request.url.path for request in collector] == ["/v1/traces", "/v1/metrics"]
    assert all(
        request.headers["content-type"] == "application/json" for request in collector
    )
    traces = json.loads(collector[0].content)["resourceSpans"][0]
    metrics = json.loads(collector[1].content)["resourceMetrics"][0]
    assert traces["resource"] == metrics["resource"]
    attrs = traces["resource"]["attributes"]
    expected = json.loads((FIXTURES / "resource.json").read_text())
    expected.update({"host.name": run.host.name, "tbhb.account": run.request.account})
    assert {a["key"]: a["value"]["stringValue"] for a in attrs} == expected
    (root,) = traces["scopeSpans"][0]["spans"]
    assert (root["name"], root["kind"]) == ("invoke_agent antigravity", 3)
    assert (root["startTimeUnixNano"], root["endTimeUnixNano"]) == ("1", "1000000001")
    assert ("status" in root) == (fixture == "file")
    assert out.getvalue() == ("ready\n" if fixture == "plain" else "")
    tokens, duration = metrics["scopeMetrics"][0]["metrics"]
    assert tokens["name"] == "gen_ai.client.token.usage"
    assert tokens["histogram"]["aggregationTemporality"] == 1
    points = tokens["histogram"]["dataPoints"]
    assert [point["sum"] for point in points] == (
        [8654, 25] if fixture == "plain" else [8663, 234]
    )
    for point, category in zip(points, ("input", "output"), strict=True):
        assert {
            "key": "gen_ai.token.type",
            "value": {"stringValue": category},
        } in point["attributes"]
    assert duration["histogram"]["dataPoints"][0]["sum"] == 1


def test_free_text_stays_in_run_output(collector: list[httpx2.Request]) -> None:
    run = run_at("http://collector")
    step = {"text_delta": MARKER, "tool_info": {"output": MARKER, "parameters": MARKER}}
    result = {
        "status": MARKER,
        "finished_reason": MARKER,
        "response": MARKER,
        "num_turns": 2,
        "usage": {"input_tokens": 5, "output_tokens": MARKER, MARKER: 8},
    }
    events = io.StringIO(
        "bad-json\nnull\n"
        + json.dumps({"event": "step_update", "step_update": step})
        + "\n"
        + json.dumps({"event": "result", "result": result})
    )
    out = io.StringIO()
    agy.finish(run, events, out, interval=(1, 2), rc=7, version="other")
    assert out.getvalue() == f"{MARKER}\n"
    assert len(collector) == 2
    assert all(MARKER.encode() not in request.content for request in collector)
    root = json.loads(collector[0].content)["resourceSpans"][0]["scopeSpans"][0][
        "spans"
    ][0]
    assert root["status"] == {"code": 2}
    assert {"key": "error.type", "value": {"stringValue": "agent_error"}} in root[
        "attributes"
    ]
    assert {"key": "process.exit.code", "value": {"intValue": "7"}} in root[
        "attributes"
    ]
    metrics = json.loads(collector[1].content)["resourceMetrics"][0]["scopeMetrics"][0][
        "metrics"
    ]
    (point,) = metrics[0]["histogram"]["dataPoints"]
    assert point["sum"] == 5


def test_no_endpoint_keeps_response(collector: list[httpx2.Request]) -> None:
    run = run_at(None)
    events = io.StringIO('{"event":"result","result":{"response":"answer"}}\n')
    out = io.StringIO()
    agy.finish(run, events, out, interval=(1, 2), rc=0, version="other")
    assert out.getvalue() == "answer\n"
    assert not collector


@pytest.mark.parametrize(
    ("result", "rc", "expected"),
    [
        ({"finished_reason": "print_timeout"}, 0, "print_timeout"),
        ({}, 3, "agent_error"),
        ({"finished_reason": "error"}, 0, "agent_error"),
        ({"status": "other"}, 0, "agent_error"),
        ({}, 7, "exit_7"),
    ],
)
def test_errors(result: dict[str, object], rc: int, expected: str) -> None:
    assert agy.error_type(result, rc, has_response=False) == expected
