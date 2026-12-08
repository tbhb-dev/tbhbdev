"""A refusal record names the rule and the tool, never the refused text."""

import json
from typing import TYPE_CHECKING

from tbhbdev.run_telemetry import refusals

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest
    from pytest_mock import MockerFixture


def test_sends_one_record_with_rule_and_tool(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "host.name=box")
    monkeypatch.setenv("TBHB_RUN_ID", "run-1")
    sent: list[tuple[str | None, dict[str, str], str]] = []

    def stub(endpoint: str | None, keys: Mapping[str, str], body: str) -> None:
        sent.append((endpoint, dict(keys), body))

    mocker.patch("tbhbdev.run_telemetry.records.send", autospec=True, side_effect=stub)

    refusals.send_refusal("no-force-push", "Bash", "guard-gh-pr")

    [(endpoint, keys, body)] = sent
    assert endpoint == "http://collector"
    assert keys == {
        "host.name": "box",
        "tbhb.run.id": "run-1",
        "tbhb.hook.name": "guard-gh-pr",
    }
    assert json.loads(body) == {
        "event": "refusal",
        "rule": "no-force-push",
        "tool": "Bash",
    }


def test_run_id_is_none_outside_a_run(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")
    monkeypatch.delenv("TBHB_RUN_ID", raising=False)
    sent: list[dict[str, str]] = []

    def stub(_endpoint: str | None, keys: Mapping[str, str], _body: str) -> None:
        sent.append(dict(keys))

    mocker.patch("tbhbdev.run_telemetry.records.send", autospec=True, side_effect=stub)

    refusals.send_refusal("no-force-push", "Bash", "unnamed")

    assert sent[0]["tbhb.run.id"] == "_none"


def test_run_id_from_the_resource_attributes_is_kept(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "tbhb.run.id=run-otel,host.name=box")
    monkeypatch.setenv("TBHB_RUN_ID", "run-env")
    sent: list[dict[str, str]] = []

    def stub(_endpoint: str | None, keys: Mapping[str, str], _body: str) -> None:
        sent.append(dict(keys))

    mocker.patch("tbhbdev.run_telemetry.records.send", autospec=True, side_effect=stub)

    refusals.send_refusal("no-force-push", "Bash", "guard-gh-pr")

    assert sent[0]["tbhb.run.id"] == "run-otel"
    assert sent[0]["host.name"] == "box"
