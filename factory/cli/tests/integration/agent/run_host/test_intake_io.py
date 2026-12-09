"""Host orchestration with fake credentials and disposable launch processes."""

import argparse
import json
import os
import signal
import socket
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import runfiles, settings
from tbhbdev.agent.decisions import request
from tbhbdev.agent.model import (
    Invalid,
)
from tbhbdev.agent.run_host import dispatcher as host_dispatcher
from tbhbdev.agent.run_host import execution as host_execution
from tbhbdev.agent.run_host import intake as host_intake
from tbhbdev.testing.builders.agent import LINUX
from tbhbdev.testing.builders.agent import settings as example_settings
from tbhbdev.testing.builders.agent_config import EXAMPLE
from tbhbdev.testing.builders.agent_host_example import (
    make_run,
    run_request,
)
from tbhbdev.testing.builders.run_host_fixtures import HOST_FIXTURES
from tbhbdev.testing.builders.run_request import BUILD, CLAUDE
lazy from tbhbdev.agent.run_host import state

__all__ = ["pytestmark"]

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

pytestmark = HOST_FIXTURES


@pytest.mark.parametrize("source", ["file", "stdin", "recorded"])
def test_hidden_dispatch_reads_request_and_restores_handlers(
    tmp_path: Path,
    config_file: Path,
    mocker: MockerFixture,
    source: str,
) -> None:
    config_file.write_text(EXAMPLE)
    expected_settings = settings.load()
    files = runfiles.RunFiles(
        Path(os.environ["XDG_STATE_HOME"]) / "tbhbdev" / "agent-runs", "example"
    )
    files.write("prompt", "example task")
    files.write("json", "driver metadata")
    value = run_request(harness="claude", claude_profile="Primary", reason="example")
    raw = json.dumps(request.to_dict(value))
    arguments = ["run-host", "example", "--host", "example-linux"]
    if source == "recorded":
        files.write("request.json", raw)
    elif source == "stdin":
        mocker.patch.object(sys.stdin, "read", autospec=True, return_value=raw)
        arguments.insert(2, "-")
    else:
        path = tmp_path / "received.json"
        path.write_text(raw)
        arguments.insert(2, str(path))
        prompt = tmp_path / "prompt"
        prompt.write_text("example task")
        arguments += ["--prompt", str(prompt)]
    before = {
        s: signal.getsignal(s) for s in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT)
    }

    def execute(
        run: state.Run,
        text: str,
        *,
        preflight_only: bool = False,
    ) -> int:
        assert preflight_only is False
        assert run.settings == expected_settings
        assert run.request.claude_profile == "primary"
        assert run.files.root == files.root
        assert files.path("run.lock").is_file()
        assert run.home == Path.home()
        assert text == "example task"
        assert run.tmpdir.is_dir()
        assert run.tmpdir.name == "tools"
        assert 0 < run.started <= time.time()
        assert 0 < run.deadline - time.monotonic() <= 120
        for number in before:
            assert signal.getsignal(number) is host_dispatcher.interrupt
        return 9

    mocker.patch.object(host_execution, "execute", autospec=True, side_effect=execute)
    assert host_dispatcher.main(arguments[1:], "example agent run-host") == 9
    assert {s: signal.getsignal(s) for s in before} == before
    assert files.path("json").read_text() == "driver metadata"


def test_host_defaults_use_fake_home_and_configured_machine(
    config_file: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    config_file.write_text(EXAMPLE)
    monkeypatch.delenv("XDG_STATE_HOME")
    mocker.patch.object(
        socket, "gethostname", autospec=True, return_value="example-linux"
    )
    root = Path.home() / ".local" / "state" / "tbhbdev" / "agent-runs"
    files = runfiles.RunFiles(root, "example")
    files.receive(run_request())
    files.write("prompt", "example task")

    def execute(
        run: state.Run,
        text: str,
        *,
        preflight_only: bool = False,
    ) -> int:
        assert preflight_only is False
        assert run.files.root == root
        assert run.host.name == "example-linux"
        assert text == "example task"
        return 37

    mocker.patch.object(host_execution, "execute", autospec=True, side_effect=execute)
    assert host_dispatcher.main(["example"], "example run-host") == 37


def test_host_passes_configured_full_access_authorization(
    config_file: Path,
    mocker: MockerFixture,
) -> None:
    config_file.write_text(EXAMPLE)
    account_path = os.environ["PATH"]
    root = Path(os.environ["XDG_STATE_HOME"]) / "tbhbdev" / "agent-runs"
    files = runfiles.RunFiles(root, "example")
    files.receive(
        run_request(
            unsandboxed=True,
            authorized_by="operator-chat-2026-11-09",
            reason="approval",
        )
    )
    files.write("prompt", "example task")

    def execute(
        run: state.Run,
        _text: str,
        *,
        preflight_only: bool = False,
    ) -> int:
        assert preflight_only is False
        assert os.environ["PATH"] == account_path
        assert run.request.unsandboxed is True
        assert run.request.authorized_by == "operator-chat-2026-11-09"
        return 37

    mocker.patch.object(host_execution, "execute", autospec=True, side_effect=execute)
    assert (
        host_dispatcher.main(["example", "--host", "example-linux"], "example run-host")
        == 37
    )


def test_main_defaults_to_the_current_host(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path)

    def load(args: object, _tmpdir: Path) -> tuple[state.Run, str]:
        assert isinstance(args, argparse.Namespace)
        assert args.host == "example-linux"
        return run, "task"

    mocker.patch.object(
        socket, "gethostname", autospec=True, return_value="example-linux"
    )
    mocker.patch.object(host_intake, "load", autospec=True, side_effect=load)
    mocker.patch.object(host_execution, "execute", autospec=True, return_value=7)
    assert host_dispatcher.main(["example"], "example") == 7


def test_main_keeps_account_path_until_request_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path / "untrusted"))

    def load(_args: object, _tmpdir: Path) -> None:
        assert os.environ["PATH"] == str(tmp_path / "untrusted")
        message = "loading probe"
        raise Invalid(message)

    mocker.patch.object(host_intake, "load", autospec=True, side_effect=load)
    assert host_dispatcher.main(["example"], "example") == 1


def test_select_host_uses_the_configured_name() -> None:
    config = example_settings()
    assert host_intake.select_host(config.hosts, LINUX.name) == LINUX
    with pytest.raises(Invalid, match="is not configured"):
        host_intake.select_host(config.hosts, "missing")


def test_claude_profile_uses_the_configured_spelling() -> None:
    data = CLAUDE | {"claude_profile": "PRIMARY", "unsandboxed": True}
    parsed = host_intake.parse_request(
        json.dumps(data), LINUX, example_settings().claude
    )
    assert parsed.claude_profile == "primary"


@pytest.mark.parametrize(
    ("value", "error"),
    [
        ([], "request must be a JSON object"),
        (BUILD | {"kind": "start"}, "kind"),
        (BUILD | {"unsandboxed": False}, "full access is required"),
        (BUILD | {"unsandboxed": True, "account": "other"}, "is not enabled"),
        (
            CLAUDE | {"unsandboxed": True, "claude_profile": "missing"},
            "is not configured",
        ),
    ],
)
def test_request_refusals(value: object, error: str) -> None:
    with pytest.raises(Invalid, match=error):
        host_intake.parse_request(json.dumps(value), LINUX, example_settings().claude)
