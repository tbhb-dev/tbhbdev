"""The public CLI dispatches both bundle commands."""

from typing import TYPE_CHECKING

import pytest
from agent_cli_example import run_agent
from agent_example import LINUX, settings
from tbhb_telemetry import exporter

from tbhbdev import secrets, userconfig
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver import startup
from tbhbdev.agent.launch import ship

if TYPE_CHECKING:
    from pathlib import Path

    from opentelemetry.sdk.trace import ReadableSpan


def _record_spans(monkeypatch: pytest.MonkeyPatch) -> list[ReadableSpan]:
    exported: list[ReadableSpan] = []

    def capture(batch: list[ReadableSpan], endpoint: str) -> None:
        assert endpoint == "http://collector.example.test:4318"
        exported.extend(batch)

    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    monkeypatch.setenv(
        "OTEL_EXPORTER_OTLP_ENDPOINT", "http://collector.example.test:4318"
    )
    monkeypatch.setenv("TBHB_TELEMETRY_ALLOW_HOSTS", "collector.example.test")
    monkeypatch.setattr(exporter, "export", capture)
    return exported


def _noop(*_args: object, **_kwargs: object) -> str:
    return ""


def _scan_text(_reference: str, **_kwargs: object) -> str:
    return '[[rules]]\nid = "tbhb-private-canary"\n'


def _quiet(*_args: object, **_kwargs: object) -> str:
    return "0.5 4 33554432 16777216 100 0 - -"


@pytest.mark.usefixtures("isolated_home")
@pytest.mark.parametrize(("rc", "outcome"), [(0, "ok"), (7, "failed")])
def test_launch_command_exports_span(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    rc: int,
    outcome: str,
) -> None:
    spans = _record_spans(monkeypatch)
    prompt = tmp_path / "brief.md"
    prompt.write_text("Carry out the task.\n", encoding="utf-8")
    userconfig.path().parent.mkdir(parents=True)
    userconfig.path().write_text('[scan]\nconfig = "vault/item/scan"\n')
    monkeypatch.setattr(secrets, "read", _scan_text)

    def poll(*_args: object) -> int:
        return rc

    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(
        cli_bundle, "installed", lambda: (b"bundle", "0" * 40, "a" * 64)
    )
    monkeypatch.setattr(ship, "send", _noop)
    monkeypatch.setattr(transport, "call", _noop)
    monkeypatch.setattr(transport, "shell", _quiet)
    monkeypatch.setattr(startup, "poll_launch", poll)

    argv = [
        "launch",
        "--host",
        LINUX.name,
        "--repo",
        "example-org/example-repo",
        "--model",
        "launch-model",
        "--effort",
        "high",
        "--profile",
        "build",
        "sample-launch",
        str(prompt),
    ]
    assert run_agent(argv) == rc
    assert len(spans) == 1
    attrs = dict(spans[0].attributes or {})
    assert attrs["tbhb.agent.outcome"] == outcome
    assert attrs["tbhb.agent.host"] == LINUX.name
    assert attrs["tbhb.agent.harness"] == "codex"
    assert attrs["tbhb.agent.model"] == "launch-model"
    assert attrs["tbhb.agent.profile"] == "build"
    assert attrs["tbhb.run.id"] == "sample-launch"


@pytest.mark.usefixtures("isolated_home")
def test_launch_invalid_exports_failed_span(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    spans = _record_spans(monkeypatch)
    assert run_agent(["launch"]) == 1
    assert capsys.readouterr().err.endswith(
        "tbhbdev agent launch: --host is required\n"
    )
    assert len(spans) == 1
    attrs = dict(spans[0].attributes or {})
    assert attrs["tbhb.agent.outcome"] == "failed"


def test_launch_command_requires_host(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_agent(["launch"]) == 1
    assert capsys.readouterr().err == "tbhbdev agent launch: --host is required\n"


def test_run_command_needs_a_run_name(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_agent(["run"]) == 1
    assert capsys.readouterr().err == "tbhbdev agent run: run name is required\n"
