# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify issue transition notes pass the repository's Vale prose rules."""

import os
import shutil
import subprocess  # nosec B404
from dataclasses import dataclass, field
from pathlib import Path
from typing import cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issue_client
from tbhbdev.content.issue import transitions
from tbhbdev.content.issue.transitions import TransitionContext
from tbhbdev.content.issue_client import Client, IssueRef
from tbhbdev.content.model import Refused
from tbhbdev.support import tools, vale
lazy from tbhbdev.support.json import Json

REF = IssueRef("tbhb-dev", "tbhbdev", 4099)


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / vale.VALE_INI).is_file():
            return parent
    message = f"cannot locate {vale.VALE_INI} above {__file__}"
    raise FileNotFoundError(message)


@pytest.fixture(scope="module")
def vale_repo(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Copy the repository's Vale config and sync pinned packages offline."""
    source = _repo_root()
    root = tmp_path_factory.mktemp("vale-repo")
    shutil.copy2(source / vale.VALE_INI, root / vale.VALE_INI)
    shutil.copytree(source / vale.STYLES, root / vale.STYLES)

    archives_raw = os.environ.get("VALE_PACKAGE_ARCHIVES", "").split()
    if archives_raw:
        vale_bin = shutil.which("vale")
        if vale_bin is None:
            message = "vale binary not found on PATH"
            raise FileNotFoundError(message)
        pkgs_dir = root / "pkgs"
        pkgs_dir.mkdir()
        staged: list[str] = []
        for entry in archives_raw:
            name, _, path_str = entry.partition("=")
            archive = Path(path_str)
            if not archive.exists() and (srcdir := os.environ.get("TEST_SRCDIR")):
                archive = Path(srcdir) / "_main" / path_str
            dest = pkgs_dir / f"{name}.zip"
            shutil.copy2(archive, dest)
            staged.append(str(dest))
        sync_ini = root / "sync.ini"
        sync_ini.write_text(
            f"StylesPath = {root / vale.STYLES}\nPackages = {', '.join(staged)}\n",
            encoding="utf-8",
        )
        subprocess.run(
            [vale_bin, f"--config={sync_ini}", "sync"],
            check=True,
            capture_output=True,
            text=True,
        )
    return root


@pytest.fixture
def real_issue_vale(
    vale_repo: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
) -> None:
    """Wire issue comment checks to the real Vale binary and repository rules."""
    vale_bin = shutil.which("vale")
    assert vale_bin is not None
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    mocker.patch.object(tools, "root", autospec=True, return_value=vale_repo)
    mocker.patch.object(tools, "find_tool", autospec=True, return_value=vale_bin)
    mocker.patch.object(
        issue_client, "vale_errors", autospec=True, side_effect=vale.errors
    )


@dataclass
class _StubClient:
    """Minimal in-memory GitHub client for issue transition tests."""

    state: str = "open"
    status: str | None = None
    comments: list[str] = field(default_factory=list)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method == "GET" and path.startswith(f"{REF.path}/comments"):
            return cast("Json", cast("object", []))
        if method == "POST":
            body = str((payload or {}).get("body", ""))
            self.comments.append(body)
            return {"id": len(self.comments)}
        if method == "PATCH":
            self.state = "open"
            return {"state": "open"}
        return {
            "node_id": "ISSUE",
            "full_name": "tbhb-dev/tbhbdev",
            "visibility": "public",
            "state": self.state,
        }

    def graphql(self, query: str, variables: Json) -> Json:
        if "planningStatuses(" in query:
            nodes = [
                {"id": f"PS_{name}", "name": name}
                for name in transitions.OPEN_WORK_STATUSES
            ]
            return {"data": {"organization": {"planningStatuses": {"nodes": nodes}}}}
        if "issueFieldValues(" in query:
            values = [{"selected": "Ready", "field": {"name": "Readiness"}}]
            return {
                "data": {
                    "repository": {"issue": {"issueFieldValues": {"nodes": values}}}
                }
            }
        if "setIssueStatus(" in query:
            self.status = str(variables["status"]).removeprefix("PS_")
            return {"data": {"setIssueStatus": {"issue": {"id": variables["issue"]}}}}
        status_value = (
            None if self.status is None else {"id": "PS", "name": self.status}
        )
        return {"data": {"repository": {"issue": {"status": status_value}}}}


def _check_issue_comment(
    api: Client, text: str, what: str, visibility: str, *, repo: str = ""
) -> None:
    del api, repo
    issue_client.check_private_and_prose(text, what, visibility)


@pytest.mark.usefixtures("real_issue_vale")
@pytest.mark.parametrize("status", transitions.OPEN_WORK_STATUSES)
@pytest.mark.parametrize(
    "reason",
    ["started", "An issue under this one started or closed."],
)
def test_move_issue_note_passes_vale_for_every_status(status: str, reason: str) -> None:
    """Move transitions pass the real repository Vale rules for every status."""
    client = _StubClient()
    ctx = TransitionContext(client=client)
    transitions.move_issue(REF, status, reason, (client, _check_issue_comment), ctx=ctx)
    assert len(client.comments) == 1
    comment = client.comments[0]
    assert status in comment
    assert reason in comment
    assert "<!-- tbhbdev-note:" in comment


@pytest.mark.usefixtures("real_issue_vale")
@pytest.mark.parametrize("status", transitions.OPEN_WORK_STATUSES)
@pytest.mark.parametrize("reason", [None, "Fix the regression."])
def test_reopen_issue_note_passes_vale_for_every_status(
    status: str, reason: str | None
) -> None:
    """Reopen transitions pass the real repository Vale rules for every status."""
    client = _StubClient(state="closed")
    ctx = TransitionContext(client=client)
    transitions.reopen_issue(
        REF,
        (client, _check_issue_comment),
        status=status,
        reason=reason,
        ctx=ctx,
    )
    assert len(client.comments) == 1
    comment = client.comments[0]
    assert "Reopened issue." in comment
    assert status in comment
    if reason is not None:
        assert reason in comment


@pytest.mark.usefixtures("real_issue_vale")
def test_vale_refuses_legacy_colon_and_todo_note() -> None:
    """Prove real ai-tells and Vale spelling rules refuse the legacy format."""
    with pytest.raises(Refused) as exc_info:
        issue_client.check_private_and_prose(
            "Work status: Todo\nReason: An issue started.",
            "issue comment",
            "PUBLIC",
        )
    message = str(exc_info.value)
    assert "ai-tells.ColonUsage" in message
    assert "Vale.Spelling" in message
