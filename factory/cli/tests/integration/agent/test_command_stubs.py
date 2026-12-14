"""The public CLI dispatches both bundle commands."""

from typing import TYPE_CHECKING

import pytest
from tbhb_telemetry import exporter

from tbhbdev import cli, secrets, userconfig
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver import startup
from tbhbdev.agent.launch import ship
from tbhbdev.install import command as install_command
from tbhbdev.testing.builders.agent import LINUX, noop, settings
from tbhbdev.testing.builders.install_world import make_repo
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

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


def _scan_text(_reference: str, **_kwargs: object) -> str:
    return '[[rules]]\nid = "tbhb-private-canary"\n'


def offline_install(*, dry_run: bool) -> int:
    assert not dry_run
    return 0


def _quiet(*_args: object, **_kwargs: object) -> str:
    return "0.5 4 33554432 16777216 100 0 - -"


@pytest.mark.parametrize(
    ("rc", "cites_design"),
    [(0, False), (7, False), (0, True)],
    ids=["success", "failure", "design-after-install"],
)
def test_launch_command_exports_span(
    tmp_path: Path,
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    rc: int,
    *,
    cites_design: bool,
) -> None:
    prompt = tmp_path / "brief.md"
    prompt.write_text("Carry out the task.\n", encoding="utf-8")
    config = userconfig.path()
    expected_designs = None
    if cites_design:
        monkeypatch.chdir(tmp_path)
        notes = make_repo(isolated_home / "Code/github.com/tbhb-dev/example")
        designs = notes / "Designs"
        designs.mkdir()
        (designs / "sample.md").write_text("Sample design\n", encoding="utf-8")
        prompt.write_text("See `Designs/sample.md`.\n", encoding="utf-8")
        assert not config.exists()
        monkeypatch.setattr(install_command, "install_next_shim", offline_install)
        assert cli.main(["install"]) == 0
        expected_designs = '{"sample.md": "Sample design\\n"}'
    config.parent.mkdir(parents=True, exist_ok=True)
    with config.open("a", encoding="utf-8") as stream:
        stream.write('\n[scan]\nconfig = "vault/item/scan"\n')
    spans = _record_spans(monkeypatch)
    monkeypatch.setattr(secrets, "read", _scan_text)

    def send(*args: object) -> None:
        assert isinstance(args[4], transport.Inputs)
        assert args[4].designs == expected_designs

    def poll(*_args: object) -> int:
        return rc

    monkeypatch.setattr(agent_settings, "load", settings)
    monkeypatch.setattr(
        cli_bundle, "installed", lambda: (b"bundle", "0" * 40, "a" * 64)
    )
    monkeypatch.setattr(ship, "send", send)
    monkeypatch.setattr(transport, "call", noop)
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
    assert attrs["tbhb.agent.outcome"] == ("failed" if rc else "ok")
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
    argv = ["launch", "--model", "m", "--effort", "high", "--profile", "scratch"]
    assert run_agent([*argv, "bad name", "brief.md"]) == 1
    assert capsys.readouterr().err.startswith("tbhbdev agent launch: ")
    assert len(spans) == 1
    attrs = dict(spans[0].attributes or {})
    assert attrs["tbhb.agent.outcome"] == "failed"


def test_run_command_needs_a_run_name(capsys: pytest.CaptureFixture[str]) -> None:
    assert run_agent(["run"]) == 1
    assert capsys.readouterr().err == "tbhbdev agent run: run name is required\n"
