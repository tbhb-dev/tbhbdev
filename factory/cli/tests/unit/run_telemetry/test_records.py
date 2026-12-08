"""Without an endpoint a run-free sender posts nothing; the environment names it."""

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.run_telemetry import records

KEYS = {"tbhb.run.id": "run-1", "host.name": "box"}


@pytest.mark.parametrize("endpoint", [None, ""])
def test_without_an_endpoint_nothing_is_sent(
    mocker: MockerFixture, endpoint: str | None
) -> None:
    def refuse(*_: object, **__: object) -> None:
        pytest.fail("posted without an endpoint")

    mocker.patch.object(records.httpx2, "post", autospec=True, side_effect=refuse)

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


def test_from_environment_falls_back_to_the_plain_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setenv("TBHB_TELEMETRY_ENDPOINT", "http://plain:4318")
    monkeypatch.delenv("OTEL_RESOURCE_ATTRIBUTES", raising=False)

    assert records.from_environment() == ("http://plain:4318", {})


def test_from_environment_skips_a_blank_otel_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "  ")
    monkeypatch.setenv("TBHB_TELEMETRY_ENDPOINT", "http://plain:4318")

    assert records.from_environment()[0] == "http://plain:4318"


def test_from_environment_prefers_the_otel_endpoint(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://otel:4318")
    monkeypatch.setenv("TBHB_TELEMETRY_ENDPOINT", "http://plain:4318")

    assert records.from_environment()[0] == "http://otel:4318"


def test_from_environment_with_both_endpoints_blank(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("OTEL_EXPORTER_OTLP_ENDPOINT", raising=False)
    monkeypatch.setenv("TBHB_TELEMETRY_ENDPOINT", " ")

    assert records.from_environment()[0] is None
