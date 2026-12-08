"""The run's root span links to its launch and names the trace for its children."""

from typing import TYPE_CHECKING

import pytest
from opentelemetry import trace as otel
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from tbhbdev.agent.run_host import trace

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

LAUNCH = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"


@pytest.fixture
def spans(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> InMemorySpanExporter:
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))

    def get_tracer(*_args: object) -> otel.Tracer:
        return provider.get_tracer("t")

    mocker.patch.object(otel, "get_tracer", autospec=True, side_effect=get_tracer)
    return exporter


def test_begin_starts_a_root_span_linked_to_the_launch(
    spans: InMemorySpanExporter,
) -> None:
    span, traceparent = trace.begin("sample", LAUNCH)
    span.end()
    (done,) = spans.get_finished_spans()
    assert done.name == "invoke_agent"
    assert done.parent is None
    assert dict(done.attributes or {})["tbhb.run.id"] == "sample"
    own = done.get_span_context()
    assert own is not None
    (link,) = done.links
    assert f"{link.context.trace_id:032x}" == LAUNCH.split("-")[1]
    assert f"{link.context.span_id:016x}" == LAUNCH.split("-")[2]
    assert f"{own.trace_id:032x}" != LAUNCH.split("-")[1]
    assert traceparent.split("-")[1:3] == [
        f"{own.trace_id:032x}",
        f"{own.span_id:016x}",
    ]


@pytest.mark.parametrize("launch", [None, "garbage"])
def test_begin_without_a_valid_launch_has_no_link(
    spans: InMemorySpanExporter, launch: str | None
) -> None:
    span, _ = trace.begin("sample", launch)
    span.end()
    (done,) = spans.get_finished_spans()
    assert isinstance(done, ReadableSpan)
    assert done.links == ()


def test_begin_without_a_tracer_still_names_a_trace() -> None:
    _, traceparent = trace.begin("sample", LAUNCH)
    version, trace_id, span_id, flags = traceparent.split("-")
    assert (version, len(trace_id), len(span_id), flags) == ("00", 32, 16, "01")
    assert trace.trace_id(traceparent) == trace_id
    assert trace_id != LAUNCH.split("-")[1]


def test_trace_id_is_none_without_a_traceparent() -> None:
    assert trace.trace_id(None) is None


def test_environment_carries_the_run_id_and_traceparent() -> None:
    assert trace.environment("sample", LAUNCH) == {
        "TBHB_RUN_ID": "sample",
        "TRACEPARENT": LAUNCH,
    }
    assert trace.environment("sample", None) == {"TBHB_RUN_ID": "sample"}
