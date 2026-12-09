"""Host orchestration with fake credentials and disposable launch processes."""

import dataclasses
import stat
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, cast
lazy import subprocess
lazy from collections.abc import Callable

import pytest
from agent_host_example import make_run
from run_host_fixtures import (
    HOST_FIXTURES,
    Child,
    preparation,
)

from tbhbdev.agent import credentials, process_group, push, runfiles, worktree_checkout
from tbhbdev.agent.run_host import auth as host_auth
from tbhbdev.agent.run_host import completion as host_completion
from tbhbdev.agent.run_host import workspace as host_workspace

__all__ = ["pytestmark"]

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.agent.run_host.state import Prepared, Run

pytestmark = HOST_FIXTURES


def test_agent_cleanup_stops_and_reaps_the_child(mocker: MockerFixture) -> None:
    child = Child()
    stopped: list[int] = []

    def stop(pid: int, grace: float, reap: Callable[[], object] | None = None) -> bool:
        assert grace == 0
        assert reap == child.poll
        stopped.append(pid)
        return True

    mocker.patch.object(process_group, "stop_started", autospec=True, side_effect=stop)
    host_auth.stop_agent(cast("subprocess.Popen[str]", child))
    assert stopped == [23]
    assert child.waits == [None]


def test_refused_auth_is_moved_whole_to_private_recovery(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    source = runfiles.private_dir(run.home / ".codex") / "auth.json"
    runfiles.atomic(source, '{"tokens":{}}')
    prepared = dataclasses.replace(prepared, auth_before=source.read_text())
    target = Path(prepared.paths.codex_home) / "auth.json"
    refreshed = '{"tokens":{"access_token":"fixture-live-token"}}'
    frozen = datetime(2026, 1, 1, tzinfo=UTC)

    def now(zone: object) -> datetime:
        assert zone is UTC
        return frozen

    mocker.patch.object(host_auth, "datetime", autospec=True).now.side_effect = now
    mkdir = Path.mkdir
    names = iter(
        (
            "example-20260101T000000.000000Z",
            "example-20260101T000000.000000Z",
            "example-20260101T000000.000001Z",
        )
    )

    def checked_mkdir(
        path: Path, mode: int = 0o777, *, parents: bool = False, exist_ok: bool = False
    ) -> None:
        if path.parent == run.home / ".codex-recovery":
            assert path.name == next(names)
            assert mode == 0o700
            assert parents is False
            assert exist_ok is False
        mkdir(path, mode, parents=parents, exist_ok=exist_ok)

    mocker.patch.object(Path, "mkdir", autospec=True, side_effect=checked_mkdir)
    expected_log = ""
    for _ in range(2):
        runfiles.private_dir(target.parent)
        runfiles.atomic(target, refreshed)
        inode = target.stat().st_ino
        assert host_completion.finish(run, prepared, None, 0) == 1
        recovered = next(
            path
            for path in (run.home / ".codex-recovery").glob("*/auth.json")
            if path.stat().st_ino == inode
        )
        assert recovered.read_text() == refreshed
        assert stat.S_IMODE(recovered.stat().st_mode) == 0o600
        assert stat.S_IMODE(recovered.parent.stat().st_mode) == 0o700
        expected_log += (
            "codex auth write-back skipped: tokens.id_token: found missing; "
            f"expected string; recovery: {recovered}\n"
        )
        assert run.files.path("log").read_text() == expected_log
    assert len(list((run.home / ".codex-recovery").glob("*/auth.json"))) == 2
    assert {p.name for p in (run.home / ".codex-recovery").iterdir()} == {
        "example-20260101T000000.000000Z",
        "example-20260101T000000.000001Z",
    }
    assert source.read_text() == prepared.auth_before
    assert "fixture-live-token" not in run.files.path("log").read_text()


@pytest.mark.parametrize("failure", [False, True])
def test_finish_removes_private_state_codex_home(
    tmp_path: Path, mocker: MockerFixture, failure: bool
) -> None:
    run = make_run(tmp_path)
    workspace = runfiles.private_dir(run.home / "worktree")
    mocker.patch.object(
        worktree_checkout, "create", autospec=True, return_value=workspace
    )
    mocker.patch.object(push, "head", autospec=True, return_value="a" * 40)
    prepared = host_workspace.prepare_workspace(run)
    directory = Path(prepared.paths.codex_home)
    assert directory == tmp_path / "state" / "tbhbdev" / "agent-codex" / run.files.name
    assert stat.S_IMODE(directory.stat().st_mode) == 0o700

    def write_back(_source: Path, destination: Path, _before: str | None) -> None:
        assert destination.parent == directory
        assert directory.is_dir()
        if failure:
            raise OSError

    mocker.patch.object(
        credentials, "auth_write_back", autospec=True, side_effect=write_back
    )
    assert host_completion.finish(run, prepared, None, 0) == int(failure)
    assert directory.exists() is failure


def prepare_with_rollout(
    tmp_path: Path, mocker: MockerFixture
) -> tuple[Run, Prepared, Path]:
    run = make_run(tmp_path)
    workspace = runfiles.private_dir(run.home / "worktree")
    mocker.patch.object(
        worktree_checkout, "create", autospec=True, return_value=workspace
    )
    mocker.patch.object(push, "head", autospec=True, return_value="a" * 40)
    mocker.patch.object(
        credentials, "auth_write_back", autospec=True, return_value=None
    )
    prepared = host_workspace.prepare_workspace(run)
    rollout = Path(prepared.paths.codex_home) / "sessions" / "rollout-a.jsonl"
    rollout.parent.mkdir()
    rollout.write_text("rollout\n")
    return run, prepared, tmp_path / "state" / "tbhbdev" / "sessions" / "kept"


def test_finish_keeps_the_rollout_before_removing_codex_home(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    run, prepared, kept = prepare_with_rollout(tmp_path, mocker)
    (Path(prepared.paths.codex_home) / "sessions" / "notes.txt").write_text("notes\n")
    assert host_completion.finish(run, prepared, None, 0) == 0
    copy = kept / run.files.name / "codex" / "rollout-a.jsonl"
    assert copy.read_text() == "rollout\n"
    assert not (kept / run.files.name / "codex" / "notes.txt").exists()
    assert not Path(prepared.paths.codex_home).exists()


def test_finish_skips_symlinked_sessions_directory(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    run = make_run(tmp_path)
    prepared = preparation(run)
    mocker.patch.object(
        credentials, "auth_write_back", autospec=True, return_value=None
    )
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "rollout-a.jsonl").write_text("outside\n")
    (Path(prepared.paths.codex_home) / "sessions").symlink_to(outside)
    assert host_auth.finish_auth(run, prepared) is None
    assert not (tmp_path / "state" / "tbhbdev" / "sessions" / "kept").exists()


@pytest.mark.parametrize("rc", [0, 3])
def test_failed_keep_retains_codex_home_and_the_exit_status(
    tmp_path: Path, mocker: MockerFixture, rc: int
) -> None:
    run, prepared, kept = prepare_with_rollout(tmp_path, mocker)
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_text("not a directory\n")
    assert host_completion.finish(run, prepared, None, rc) == rc
    assert (Path(prepared.paths.codex_home) / "sessions" / "rollout-a.jsonl").exists()
    log = run.files.path("log").read_text()
    assert "codex rollout copy failed: NotADirectoryError" in log
