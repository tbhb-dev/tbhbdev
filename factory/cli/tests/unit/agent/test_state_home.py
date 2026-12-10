"""Every run-host state directory follows the absolute XDG state contract."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import runfiles, settings
from tbhbdev.agent.run_host import dispatcher, paths
from tbhbdev.agent.worktree import mirror as worktree_mirror
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.mark.parametrize("value", [None, "", "relative/state", "absolute"])
def test_run_host_state_requires_an_absolute_override(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    value: str | None,
) -> None:
    run = make_run(tmp_path)
    monkeypatch.setenv("HOME", str(run.home))
    if value == "absolute":
        value = str(tmp_path / "state")
    if value is None:
        monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    else:
        monkeypatch.setenv("XDG_STATE_HOME", value)
    state = (
        Path(value) if value and value.startswith("/") else run.home / ".local/state"
    )
    assert worktree_mirror.mirror_path(run.home, run.request.repo) == (
        state / "tbhbdev/agent-mirrors/github.com/tbhb-dev/example-repo.git"
    )
    created: list[str] = []
    private_dir = runfiles.private_dir

    def record(path: Path) -> Path:
        created.append(str(path))
        return private_dir(path)

    mocker.patch.object(runfiles, "private_dir", autospec=True, side_effect=record)
    mocker.patch.object(settings, "load", autospec=True, return_value=run.settings)
    assert (
        dispatcher.main(
            ["example", str(tmp_path / "missing-request"), "--host", run.host.name],
            "agent",
        )
        == 1
    )
    assert (state / "tbhbdev/agent-runs/example.exit_code").read_text() == "1\n"
    assert str(state / "tbhbdev/agent-runs") in created
    assert paths.planned_paths(run).codex_home == str(
        state / "tbhbdev/agent-codex/example"
    )
