# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the issue transition notes with the repository's Vale configuration."""

import os
import shutil
import subprocess
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.content import issue_client, issues
from tbhbdev.content.issue.transitions import OPEN_WORK_STATUSES
from tbhbdev.support import vale

if TYPE_CHECKING:
    from pytest_mock import MockerFixture


@pytest.fixture(scope="module")
def transition_vale_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    workspace = Path(__file__).absolute().parents[6]
    sync_runner = os.environ.get("CLI_TEST_VALE_SYNC")
    if sync_runner is None:
        return workspace

    root = tmp_path_factory.mktemp("transition-vale")
    shutil.copyfile(workspace / vale.VALE_INI, root / vale.VALE_INI)
    shutil.copytree(workspace / vale.STYLES, root / vale.STYLES)
    subprocess.run(
        ["bash", str(workspace / sync_runner)],
        cwd=workspace,
        env=os.environ | {"BUILD_WORKSPACE_DIRECTORY": str(root)},
        check=True,
    )
    return root


@pytest.fixture
def real_issue_comment_scans(
    transition_vale_root: Path,
    private_issue_scans: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> list[tuple[str, str]]:
    monkeypatch.chdir(transition_vale_root)
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=vale.errors
    )
    return private_issue_scans


@pytest.mark.parametrize("status", OPEN_WORK_STATUSES)
@pytest.mark.parametrize("reopen", [False, True])
def test_transition_note_passes_vale(
    status: str,
    reopen: bool,
    real_issue_comment_scans: list[tuple[str, str]],
    mocker: MockerFixture,
) -> None:
    ref = issues.IssueRef("example", "demo", 7)
    client = mocker.Mock(spec=issue_client.Client)
    client.rest.return_value = {
        "state": "closed" if reopen else "open",
        "full_name": "example/demo",
        "visibility": "private",
    }
    nodes = [{"id": "PS", "name": status}]
    fields = [{"field": {"name": "Readiness"}, "selected": "Ready"}]
    client.graphql.return_value = {
        "data": {
            "organization": {"planningStatuses": {"nodes": nodes}},
            "repository": {"issue": {"issueFieldValues": {"nodes": fields}}},
        }
    }
    ctx = issues.TransitionContext(client=client, dry_run=True)
    reason = "The reproduction is ready."
    if reopen:
        issues.reopen_issue(ref, status=status, reason=reason, ctx=ctx)
    else:
        issues.move_issue(ref, status, reason, ctx=ctx)

    ((body, kind),) = real_issue_comment_scans
    assert kind == "issue comment"
    assert f"The work status is `{status}`." in body
    assert body.endswith(f"\n\n{reason}")
