"""A refusal record names the rule and the tool, never the refused text."""

import json
from typing import TYPE_CHECKING

from tbhbdev.run_telemetry import refusals

if TYPE_CHECKING:
    from collections.abc import Mapping

    import pytest


def test_sends_one_record_with_rule_and_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector")
    monkeypatch.setenv("OTEL_RESOURCE_ATTRIBUTES", "tbhb.run.id=run-1")
    sent: list[tuple[str | None, dict[str, str], str]] = []

    def stub(endpoint: str | None, keys: Mapping[str, str], body: str) -> None:
        sent.append((endpoint, dict(keys), body))

    monkeypatch.setattr("tbhbdev.run_telemetry.records.send", stub)

    refusals.send_refusal("no-force-push", "Bash")

    [(endpoint, keys, body)] = sent
    assert endpoint == "http://collector"
    assert keys == {"tbhb.run.id": "run-1"}
    assert json.loads(body) == {
        "event": "refusal",
        "rule": "no-force-push",
        "tool": "Bash",
    }
