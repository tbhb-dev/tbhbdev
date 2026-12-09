"""Shared test inputs and clocks for coordinator I/O tests."""

import itertools
from pathlib import PurePosixPath
from types import SimpleNamespace
from typing import TYPE_CHECKING

from agent_cli_example import run_agent

from tbhbdev.agent import lifecycle, metadata
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.driver import hosts, startup, version_heal
from tbhbdev.agent.driver import launch as coordinator
from tbhbdev.agent.launch import command as launch_command
from tbhbdev.support import polling
from tbhbdev.testing.builders.agent_driver_example import launch_arguments
from tbhbdev.testing.builders.agent_example import MARKER, settings

if TYPE_CHECKING:
    from collections.abc import Callable

    import pytest

    from tbhbdev.testing.builders.agent_driver_example import Remote


CONFIG = settings(reference=f"{MARKER}/{MARKER}/{MARKER}")


COMMIT = "0123456789abcdef0123456789abcdef01234567"


PREPARE = coordinator.prepare


def arguments(remote: Remote, *options: str) -> list[str]:
    return launch_arguments(remote.prompt, *options)


def launch(remote: Remote, *options: str) -> int:
    return run_agent(arguments(remote, *options))


def command(verb: str, *options: str) -> int:
    return run_agent([verb, "sample", *options])


def kept() -> str:
    tree = repo.clone_path(
        PurePosixPath("."), metadata.load(CONFIG, "sample").request.repo
    )
    return f"sample: worktree kept at example-linux:~/{tree}/.worktrees/agent-sample\n"


def set_clock(
    monkeypatch: pytest.MonkeyPatch,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None] = lambda _: None,
) -> None:
    clock = SimpleNamespace(monotonic=monotonic, sleep=sleep)
    for module in (launch_command, hosts, lifecycle, polling, startup, version_heal):
        monkeypatch.setattr(module, "time", clock)


def ticking(monkeypatch: pytest.MonkeyPatch, step: float = 100) -> None:
    ticks = itertools.count()
    set_clock(monkeypatch, lambda: next(ticks) * step)
