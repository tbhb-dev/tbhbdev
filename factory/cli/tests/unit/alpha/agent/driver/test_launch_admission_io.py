"""`agent launch` records the admission reading and host span tags."""

from __future__ import annotations

import dataclasses
import json
from typing import TYPE_CHECKING, NoReturn

import pytest
from agent_example import LINUX, settings

from tbhbdev import telemetry
from tbhbdev.alpha.agent import cli_bundle, transport
from tbhbdev.alpha.agent import settings as agent_settings
from tbhbdev.alpha.agent.decisions import limits
from tbhbdev.alpha.agent.driver import metadata, startup, version_heal
from tbhbdev.alpha.agent.launch import command, ship
from tbhbdev.alpha.agent.model import Invalid

if TYPE_CHECKING:
    from pathlib import Path

PROG = "tbhbdev alpha agent launch"
DIGEST = "b" * 64
PROBE = "1.5 32 33554432 16777216 100 0 0.75 -\n3 1"
READING = limits.AdmissionReading(1.5, 32, 16_777_216, 0.75, 1, 3)
HOST_TAGS = {f"tbhb.agent.host.{k}": v for k, v in READING.to_dict().items()}


def _forbid(*_args: object, **_kwargs: object) -> NoReturn:
    raise AssertionError


def _argv(prompt: Path, *extra: str) -> list[str]:
    return [
        *("--host", LINUX.name, "--repo", "example-org/example-repo"),
        *("--model", "m", "--effort", "high", "--profile", "build"),
        *extra,
        "sample",
        str(prompt),
    ]


@pytest.fixture
def prompt(tmp_path: Path) -> Path:
    path = tmp_path / "brief.md"
    path.write_text("Carry out the example.\n")
    return path


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch, isolated_home: Path) -> dict[str, object]:
    assert isolated_home.is_dir()
    cfg = settings()
    monkeypatch.setattr(agent_settings, "load", lambda: cfg)
    monkeypatch.setattr(cli_bundle, "installed", lambda: (b"x", "0" * 40, DIGEST))
    monkeypatch.setattr(ship, "send", lambda *_a: None)
    monkeypatch.setattr(transport, "call", lambda *_a, **_k: "")
    monkeypatch.setattr(startup, "poll_launch", lambda *_a: 0)
    monkeypatch.setattr(version_heal, "heal_candidate", _forbid)
    attributes: dict[str, object] = {}
    monkeypatch.setattr(telemetry, "attributes", attributes.update)
    return attributes


def _probe(monkeypatch: pytest.MonkeyPatch, answer: str) -> list[str]:
    scripts: list[str] = []

    def shell(_settings: object, _host: object, script: str, **_kw: object) -> str:
        scripts.append(script)
        return "" if script.startswith("# tbhbdev-check-slot\n") else answer

    monkeypatch.setattr(transport, "shell", shell)
    return scripts


def test_admitted_launch_saves_the_probe_reading_and_tags_the_span(
    prompt: Path, recorded: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    scripts = _probe(monkeypatch, PROBE)
    assert command.main(_argv(prompt), PROG) == 0
    assert [script.splitlines()[0] for script in scripts] == [
        "# tbhbdev-limits",
        "# tbhbdev-check-slot",
    ]
    raw = json.loads(metadata.metadata_path("sample").read_text())
    assert raw["admission"] == READING.to_dict()
    assert metadata.load(agent_settings.load(), "sample").admission == READING
    assert {k: v for k, v in recorded.items() if k in HOST_TAGS} == HOST_TAGS
    assert "tbhb.agent.reason" not in recorded


def test_busy_host_refuses_with_reason_and_numbers_before_saving(
    prompt: Path, recorded: dict[str, object], monkeypatch: pytest.MonkeyPatch
) -> None:
    _probe(monkeypatch, "9 4 33554432 16777216 100 0 0.75 -\n3 1")
    monkeypatch.setattr(ship, "send", _forbid)
    with pytest.raises(Invalid, match="load 9 >= limit 4"):
        command.main(_argv(prompt), PROG)
    assert recorded["tbhb.agent.outcome"] == "refused"
    assert recorded["tbhb.agent.reason"] == "load"
    assert recorded["tbhb.agent.host.load"] == 9.0
    assert recorded["tbhb.agent.host.held_slots"] == 3
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.usefixtures("recorded")
def test_ignore_limits_admits_a_busy_host(
    prompt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _probe(monkeypatch, "9 4 33554432 16777216 100 0 0.75 -\n3 1")
    assert command.main(_argv(prompt, "--ignore-limits"), PROG) == 0
    admission = metadata.load(agent_settings.load(), "sample").admission
    assert admission is not None
    assert admission.load == 9.0


@pytest.mark.usefixtures("recorded")
def test_disabled_host_refuses_without_probing(
    prompt: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    off = dataclasses.replace(LINUX, max_concurrent_runs=0)
    cfg = dataclasses.replace(settings(), hosts=(off,))
    monkeypatch.setattr(agent_settings, "load", lambda: cfg)
    monkeypatch.setattr(transport, "shell", _forbid)
    with pytest.raises(Invalid, match="max_concurrent_runs is 0"):
        command.main(_argv(prompt), PROG)
    assert not metadata.metadata_path("sample").exists()
