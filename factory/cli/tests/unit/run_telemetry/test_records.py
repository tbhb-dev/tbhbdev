"""Without an endpoint a run-free sender posts nothing; the environment names it."""

import pytest

from tbhbdev.run_telemetry import records

KEYS = {"tbhb.run.id": "run-1", "host.name": "box"}


@pytest.mark.parametrize("endpoint", [None, ""])
def test_without_an_endpoint_nothing_is_sent(
    monkeypatch: pytest.MonkeyPatch, endpoint: str | None
) -> None:
    def refuse(*_: object, **__: object) -> None:
        pytest.fail("posted without an endpoint")

    monkeypatch.setattr(records.httpx2, "post", refuse)

    records.send(endpoint, KEYS, "hello")


def test_from_environment_reads_endpoint_and_keys(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector:4318")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "tbhb.run.id=run-1,host.name=box")

    assert records.from_environment() == ("http://collector:4318", KEYS)


def test_from_environment_without_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.delenv("OTEL_RESOURCE_ATTRIBUTES", raising=False)

    assert records.from_environment() == (None, {})
