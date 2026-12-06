"""Start the run's `invoke_agent` span, linked to the launch that began it."""

import secrets
from typing import TYPE_CHECKING

lazy from opentelemetry import trace
lazy from opentelemetry.context import Context
lazy from opentelemetry.trace.propagation.tracecontext import (
    TraceContextTextMapPropagator,
)

if TYPE_CHECKING:
    from opentelemetry.trace import Span

ENV = "TRACEPARENT"
RUN_ENV = "TBHB_RUN_ID"


def begin(run_name: str, launch: str | None) -> tuple[Span, str]:
    """The run's root span and the `traceparent` that names it.

    The span has no parent. It links to the launch span in LAUNCH, a
    `traceparent` the launch sent, when that value is valid. Without an
    installed tracer the span is inert and the `traceparent` holds fresh ids,
    so the index and the children still carry one trace id.
    """
    links = []
    if launch is not None:
        remote = trace.get_current_span(
            TraceContextTextMapPropagator().extract({"traceparent": launch})
        ).get_span_context()
        if remote.is_valid:
            links.append(trace.Link(remote))
    span = trace.get_tracer(__name__).start_span(
        "invoke_agent",
        context=Context(),
        links=links,
        attributes={"gen_ai.operation.name": "invoke_agent", "tbhb.run.id": run_name},
    )
    own = span.get_span_context()
    if not own.is_valid:
        return span, f"00-{secrets.token_hex(16)}-{secrets.token_hex(8)}-01"
    flags = int(own.trace_flags)
    return span, f"00-{own.trace_id:032x}-{own.span_id:016x}-{flags:02x}"


def trace_id(traceparent: str | None) -> str | None:
    return None if traceparent is None else traceparent.split("-")[1]


def environment(run_name: str, traceparent: str | None) -> dict[str, str]:
    """The variables that join a child's signals to the run and its trace."""
    env = {RUN_ENV: run_name}
    if traceparent is not None:
        env[ENV] = traceparent
    return env
