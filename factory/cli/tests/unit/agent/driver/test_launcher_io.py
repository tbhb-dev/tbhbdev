"""Any session with a name may start a reviewer-role run."""

import dataclasses
import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import metadata
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.launch import launcher
from tbhbdev.agent.model import Invalid, Settings
from tbhbdev.testing.builders.agent import settings
from tbhbdev.testing.builders.agent_driver import Remote, launch_arguments, setup
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

type SessionName = tuple[str | None, str | None]

# The conftest replaces `launcher.session`; these tests read the real one.
REAL_SESSION = launcher.session

pytestmark = pytest.mark.usefixtures("isolated_home")  # noqa: V107


def named(name: str | None, session_id: str | None) -> Callable[..., SessionName]:
    def session(*_: object) -> SessionName:
        return name, session_id

    return session


@pytest.fixture
def remote(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> Remote:
    result = setup(tmp_path, monkeypatch)
    mocker.patch.object(agent_settings, "load", autospec=True, side_effect=settings)
    return result


@pytest.mark.parametrize("session", ["tools", "example-repo", "helper"])
@pytest.mark.parametrize("profile", ["build", "review"])
def test_a_named_session_can_launch_reviews_for_any_repo(
    remote: Remote,
    mocker: MockerFixture,
    session: str,
    profile: str,
) -> None:
    mocker.patch.object(
        launcher, "session", autospec=True, side_effect=named(session, "s")
    )
    arguments = launch_arguments(
        remote.prompt, *(("--role", "reviewer") if profile == "build" else ())
    )
    arguments[arguments.index("build")] = profile
    if profile == "review":
        arguments[-2:-2] = ["--ref", "a" * 40]
    assert run_agent(arguments) == 0
    run = metadata.load(settings(), "sample")
    assert run.launched_by == (session, "s")
    assert run.request.max_concurrent_runs == 3


@pytest.mark.parametrize("profile", ["build", "review"])
def test_a_reviewer_launch_without_a_session_name_is_refused(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    profile: str,
) -> None:
    mocker.patch.object(
        launcher, "session", autospec=True, side_effect=named(None, "s")
    )
    arguments = launch_arguments(
        remote.prompt, *(("--role", "reviewer") if profile == "build" else ())
    )
    arguments[arguments.index("build")] = profile
    if profile == "review":
        arguments[-2:-2] = ["--ref", "a" * 40]
    assert run_agent(arguments) != 0
    assert (
        "name the launching session via the tmux pane title" in capsys.readouterr().err
    )
    assert not metadata.metadata_path("sample").exists()


def test_a_build_launch_without_a_session_name_records_unknown(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    mocker.patch.object(
        launcher, "session", autospec=True, side_effect=named(None, None)
    )
    assert run_agent(launch_arguments(remote.prompt)) == 0
    assert run_agent(["status", "sample"]) == 0
    assert "launcher=unknown" in capsys.readouterr().out
    assert metadata.load(settings(), "sample").launched_by == (None, None)


def reading(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    *,
    title: str | None,
    session_id: str | None,
) -> tuple[str | None, str | None]:
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    if session_id is not None:
        monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", session_id)
    if title is not None:
        monkeypatch.setenv("TMUX_PANE", "%9")

        def answer(*_: object, **__: object) -> subprocess.CompletedProcess[bytes]:
            return subprocess.CompletedProcess([], 0, f"{title}\n".encode(), b"")

        mocker.patch(
            "tbhbdev.support.process.subprocess.run", autospec=True, side_effect=answer
        )
    return REAL_SESSION()


def test_the_session_reads_the_pane_title_and_id(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    assert reading(monkeypatch, mocker, title="✳ helper", session_id="abc") == (
        "helper",
        "abc",
    )


# `printf %s abc | sha256sum`, cut to 16 characters as commit trailers do.
ABC_NAME = "session/sha-256-64:ba7816bf8f01cfea"


@pytest.mark.parametrize("title", [None, "", "✳", "  "])
def test_the_session_is_named_for_its_id_without_a_pane_or_title(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, title: str | None
) -> None:
    assert reading(monkeypatch, mocker, title=title, session_id="abc") == (
        ABC_NAME,
        "abc",
    )


@pytest.mark.parametrize("title", [None, "", "✳", "  "])
def test_the_session_has_no_name_without_a_pane_title_or_id(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, title: str | None
) -> None:
    assert reading(monkeypatch, mocker, title=title, session_id=None) == (None, None)


@pytest.mark.parametrize(
    "outcome",
    [
        OSError("no tmux"),
        FileNotFoundError("no tmux"),
        subprocess.TimeoutExpired("t", 5),
        subprocess.CompletedProcess([], 1, b"", b"failed"),
    ],
)
def test_the_session_has_no_name_when_tmux_fails(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, outcome: object
) -> None:
    monkeypatch.setenv("TMUX_PANE", "%9")

    def fail(*_: object, **__: object) -> subprocess.CompletedProcess[bytes]:
        if isinstance(outcome, BaseException):
            raise outcome
        assert isinstance(outcome, subprocess.CompletedProcess)
        return outcome

    mocker.patch(
        "tbhbdev.support.process.subprocess.run", autospec=True, side_effect=fail
    )
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    assert REAL_SESSION() == (None, None)


WORKER = "/opt/worker/bin/worker"


def matched(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, *, found: bool
) -> list[str | None]:
    """Make the worker match or not, and record the path each lookup was given."""
    asked: list[str | None] = []

    def refusal(registered: str | None) -> str | None:
        asked.append(registered)
        return None if found else "no ancestor process runs the worker"

    mocker.patch.object(
        launcher.worker_identity, "refusal", autospec=True, side_effect=refusal
    )
    monkeypatch.delenv("TMUX_PANE", raising=False)
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    return asked


def test_a_matched_worker_launches_as_worker_slash_the_workflow(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc")
    assert REAL_SESSION("run:7", WORKER) == ("worker/run:7", "abc")
    assert asked == [WORKER]


def test_an_unmatched_worker_flag_is_refused_with_the_reason(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    matched(monkeypatch, mocker, found=False)
    with pytest.raises(Invalid) as caught:
        REAL_SESSION("run:7", WORKER)
    assert str(caught.value) == (
        "--worker-workflow needs the registered worker: "
        "no ancestor process runs the worker"
    )


def test_no_flag_pane_or_id_has_no_name(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    assert REAL_SESSION(None, WORKER) == (None, None)
    assert asked == []


def test_the_tmux_pane_keeps_priority_over_the_worker(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    assert reading(monkeypatch, mocker, title="✳ helper", session_id=None) == (
        "helper",
        None,
    )
    assert REAL_SESSION("run:7", WORKER) == ("helper", None)
    assert asked == []


def test_the_tmux_pane_keeps_priority_over_an_unmatched_worker_flag(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    asked = matched(monkeypatch, mocker, found=False)
    reading(monkeypatch, mocker, title="✳ helper", session_id=None)
    assert REAL_SESSION("run:7", None) == ("helper", None)
    assert asked == []


def worker_arguments(remote: Remote, *options: str) -> list[str]:
    arguments = launch_arguments(remote.prompt, *options)
    arguments[arguments.index("build")] = "review"
    arguments[-2:-2] = ["--ref", "a" * 40]
    return arguments


def test_a_review_prepares_for_a_matched_worker(
    remote: Remote, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    mocker.patch.object(launcher, "session", autospec=True, side_effect=REAL_SESSION)

    def load() -> Settings:
        return dataclasses.replace(settings(), worker_path=WORKER)

    mocker.patch.object(agent_settings, "load", autospec=False, new=load)
    arguments = worker_arguments(remote, "--worker-workflow", "run:7")
    assert run_agent(arguments) == 0
    assert metadata.load(settings(), "sample").launched_by == ("worker/run:7", None)
    assert asked == [WORKER]


def test_the_worker_launcher_shows_in_the_status(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    matched(monkeypatch, mocker, found=True)
    mocker.patch.object(launcher, "session", autospec=True, side_effect=REAL_SESSION)
    assert run_agent(worker_arguments(remote, "--worker-workflow", "w1")) == 0
    assert run_agent(["status", "sample"]) == 0
    assert "launcher=worker/w1" in capsys.readouterr().out


def test_a_review_flag_without_a_matched_worker_is_refused(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    matched(monkeypatch, mocker, found=False)
    mocker.patch.object(launcher, "session", autospec=True, side_effect=REAL_SESSION)
    arguments = worker_arguments(remote, "--worker-workflow", "run:7")
    assert run_agent(arguments) == 1
    assert capsys.readouterr().err == (
        "tbhbdev agent launch: --worker-workflow needs the registered worker: "
        "no ancestor process runs the worker\n"
    )
    assert not metadata.metadata_path("sample").exists()


def test_a_review_without_a_pane_records_the_session_name(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    monkeypatch.setenv("CLAUDE_CODE_SESSION_ID", "abc")
    mocker.patch.object(launcher, "session", autospec=True, side_effect=REAL_SESSION)
    assert run_agent(worker_arguments(remote)) == 0
    assert metadata.load(settings(), "sample").launched_by == (ABC_NAME, "abc")
    assert run_agent(["status", "sample"]) == 0
    assert f"launcher={ABC_NAME}" in capsys.readouterr().out
    assert asked == []


def test_a_review_without_a_pane_id_or_flag_is_refused(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    mocker.patch.object(launcher, "session", autospec=True, side_effect=REAL_SESSION)
    assert run_agent(worker_arguments(remote)) != 0
    assert (
        "name the launching session via the tmux pane title" in capsys.readouterr().err
    )
    assert asked == []


def test_the_flag_is_refused_for_a_build_without_the_reviewer_role(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    asked = matched(monkeypatch, mocker, found=True)
    mocker.patch.object(launcher, "session", autospec=True, side_effect=REAL_SESSION)
    arguments = launch_arguments(remote.prompt, "--worker-workflow", "w1")
    assert run_agent(arguments) == 1
    assert capsys.readouterr().err == (
        "tbhbdev agent launch: --worker-workflow applies to reviewer-role runs only\n"
    )
    assert asked == []


def test_a_bad_workflow_id_is_a_usage_error(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    arguments = worker_arguments(remote, "--worker-workflow", "a b")
    assert run_agent(arguments) == 2
    assert "1 to 128 characters" in capsys.readouterr().err


def test_the_session_asks_tmux_for_the_pane_title(
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    calls: list[tuple[list[str], dict[str, object]]] = []

    def run(argv: list[str], **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, 0, b"helper\n", b"")

    monkeypatch.setenv("TMUX_PANE", "%9")
    monkeypatch.delenv("CLAUDE_CODE_SESSION_ID", raising=False)
    mocker.patch(
        "tbhbdev.support.process.subprocess.run", autospec=True, side_effect=run
    )
    assert REAL_SESSION() == ("helper", None)
    assert calls == [
        (
            ["tmux", "display-message", "-p", "-t", "%9", "#{pane_title}"],
            {
                "input": None,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "timeout": launcher.TMUX_TIMEOUT_SECONDS,
                "cwd": None,
                "env": None,
                "pass_fds": (),
                "check": False,
            },
        )
    ]
    assert launcher.TMUX_TIMEOUT_SECONDS == 5
