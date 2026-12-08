"""A launch without `--host` chooses an eligible host and exits 3 when none is."""

import dataclasses
from typing import TYPE_CHECKING

import pytest
from agent_example import LINUX, settings

from tbhbdev import telemetry
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.driver import metadata, startup
from tbhbdev.agent.launch import command, ship

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.agent.model import Host, Settings

QUIET = "0.5 4 33554432 16777216 100 0 - -"
BUSY = "9 4 33554432 16777216 100 0 0.75 -\n3 1"


def noop(*_args: object, **_kwargs: object) -> str:
    return ""


@pytest.fixture
def argv(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, isolated_home: Path
) -> list[str]:
    assert isolated_home.is_dir()
    prompt = tmp_path / "brief.md"
    prompt.write_text("Carry out the example.\n")
    monkeypatch.setattr(cli_bundle, "installed", lambda: (b"cli", "a" * 40, "b" * 64))
    monkeypatch.setattr(ship, "send", noop)
    monkeypatch.setattr(transport, "call", noop)
    monkeypatch.setattr(startup, "poll_launch", lambda *_a: 0)
    opts = ("--model", "example-model", "--effort", "high", "--profile", "scratch")
    return [*opts, "sample", str(prompt)]


def pool(monkeypatch: pytest.MonkeyPatch, **hosts: dict[str, object]) -> Settings:
    members = [dataclasses.replace(LINUX, name=n, **kw) for n, kw in hosts.items()]
    cfg = dataclasses.replace(settings(), hosts=tuple(members))
    monkeypatch.setattr(agent_settings, "load", lambda: cfg)
    return cfg


def test_launch_without_host_skips_an_unreachable_host_for_the_next(
    argv: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    cfg = pool(monkeypatch, down={"auto_select": True}, up={"auto_select": True})
    tags: dict[str, object] = {}
    monkeypatch.setattr(telemetry, "attributes", tags.update)

    def shell(_settings: object, host: Host, *_a: object, **_kw: object) -> str:
        if host.name == "down":
            raise transport.TransportError(host.name)
        return QUIET

    monkeypatch.setattr(transport, "shell", shell)
    assert command.main(argv, "launch") == 0
    assert tags["tbhb.agent.host"] == "up"
    assert metadata.load(cfg, "sample").host.name == "up"
    assert command.main(["--help"], "launch") == 0


def test_launch_without_host_exits_3_naming_each_refused_host(
    argv: list[str],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    pool(
        monkeypatch,
        off={},
        none={"auto_select": True, "max_concurrent_runs": 0},
        busy={"auto_select": True},
    )
    monkeypatch.setattr(transport, "shell", lambda *_a, **_kw: BUSY)
    assert command.main(argv, "launch") == 3
    err = capsys.readouterr().err
    for line in ("off: auto_select is off", "none: max_concurrent_runs is 0"):
        assert line in err
    assert "busy: load 9 >= limit 4" in err
    assert not metadata.metadata_path("sample").exists()
