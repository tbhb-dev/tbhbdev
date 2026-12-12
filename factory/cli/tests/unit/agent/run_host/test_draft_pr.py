"""Describe the state of a build at its fault exit."""

import re
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING

import httpx2
import pytest

from tbhbdev.agent.run_host import draft_pr
from tbhbdev.agent.run_host.state import Run
from tbhbdev.pull_request.body import UNFINISHED_MARK

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

SAVE = "chore(agent): rescue the saved work of a failed run"


def test_title_uses_the_first_valid_work_subject(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    check = mocker.patch.object(
        draft_pr.pr_title,
        "title_problems",
        autospec=True,
        side_effect=[["invalid title"], []],
    )

    assert draft_pr.title([SAVE, "invalid", "fix: recent", "fix: older"], tmp_path) == (
        "fix: recent"
    )
    assert [call.args for call in check.call_args_list] == [
        ("invalid",),
        ("fix: recent",),
    ]
    assert draft_pr.title([SAVE], tmp_path) is None


def test_title_shortens_subjects_that_are_all_too_long(
    tmp_path: Path, mocker: MockerFixture
) -> None:
    def problems(title: str, *, cwd: Path) -> list[str]:
        assert cwd == tmp_path
        return ["too long"] if len(title) > draft_pr.pr_title.MAX_TITLE else []

    mocker.patch.object(
        draft_pr.pr_title, "title_problems", autospec=True, side_effect=problems
    )
    newest = "feat(cli): " + "describe the rescue draft title in much detail " * 2
    older = "fix(cli): " + "older subject that is also far too long " * 2

    shortened = draft_pr.title([SAVE, newest.strip(), older.strip()], tmp_path)

    assert shortened is not None
    assert len(shortened) <= draft_pr.pr_title.MAX_TITLE
    assert shortened.startswith("feat(cli): describe the rescue")
    assert shortened.endswith("...")


def test_the_save_subject_is_a_conventional_commit_subject() -> None:
    assert draft_pr.SAVE == SAVE
    assert re.fullmatch(r"chore\(agent\): rescue \S.*", SAVE)
    assert len(SAVE) <= 72


def test_body_is_a_fixed_template_that_links_the_failure_output() -> None:
    link = "https://github.com/example/repo/actions?query=branch%3Aagent%2Fx"
    text = draft_pr.body(link)
    assert text.startswith(UNFINISHED_MARK)
    assert f"]({link})" in text
    assert "exit_code" not in text
    assert "Issue note" not in text


def test_open_draft_skips_kept_local_publication(mocker: MockerFixture) -> None:
    written: list[tuple[str, str]] = []

    def record(name: str, text: str) -> None:
        written.append((name, text))

    run = mocker.create_autospec(Run, instance=True)
    run.files = SimpleNamespace(write=record)
    draft_pr.open_draft(
        run,
        Path("workspace"),
        "kept local: secret scan found a secret",
    )
    assert written == []


def draft_run(
    mocker: MockerFixture, tmp_path: Path, repo: str, head: str, base: str = "aaa"
) -> tuple[Run, list[tuple[str, str]]]:
    for name, text in (("head", head), ("base", base)):
        if text:
            (tmp_path / name).write_text(text + "\n")
    written: list[tuple[str, str]] = []

    def path(name: str) -> Path:
        return tmp_path / name

    def write(name: str, text: str) -> None:
        written.append((name, text))

    files = SimpleNamespace(
        name="run",
        root=tmp_path,
        path=path,
        write=write,
    )
    request = SimpleNamespace(repo=repo, start_ref=None, fetch_refs=(), account="a")
    settings = SimpleNamespace(credentials=[SimpleNamespace(account="a")])
    run = mocker.create_autospec(Run, instance=True)
    run.files, run.request, run.settings = files, request, settings
    return run, written


@pytest.mark.parametrize(
    ("head", "base"), [("", ""), ("aaa", "aaa")], ids=["no head", "base only"]
)
def test_open_draft_skips_a_run_without_new_work(
    mocker: MockerFixture, tmp_path: Path, head: str, base: str
) -> None:
    run, written = draft_run(mocker, tmp_path, "tbhb-dev/tbhbdev", head, base or "aaa")

    draft_pr.open_draft(run, tmp_path, "published")

    expected = (
        [("log", f"draft pull request: not opened: {draft_pr.NO_TITLE}\n")]
        if head
        else []
    )
    assert written == expected


def test_open_draft_logs_an_unsupported_repository(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    run, written = draft_run(mocker, tmp_path, "example.com/org/repo", "bbb")

    draft_pr.open_draft(run, tmp_path, "published")

    assert written == [
        ("log", "draft pull request: not opened: unsupported repository\n")
    ]


@pytest.mark.parametrize(
    ("found", "recorded"),
    [({"number": 1}, [("pr", "1\n")]), ({"number": True}, []), ("odd", [])],
)
def test_open_draft_records_the_pull_request_the_branch_already_has(
    tmp_path: Path, mocker: MockerFixture, found: object, recorded: list[object]
) -> None:
    run, written = draft_run(mocker, tmp_path, "tbhb-dev/tbhbdev", "bbb")
    client = mocker.create_autospec(httpx2.Client, instance=True)
    response = mocker.create_autospec(httpx2.Response, instance=True)
    client.__enter__.return_value = client
    client.get.return_value = response
    response.raise_for_status.return_value = response
    response.json.return_value = [found]
    mocker.patch.object(draft_pr.httpx2, "Client", autospec=True, return_value=client)
    mocker.patch.object(draft_pr.github_tls, "public_roots", autospec=True)
    mocker.patch.object(
        draft_pr.credentials, "github_token", autospec=True, return_value="t"
    )
    mocker.patch.object(draft_pr.push, "publication", autospec=True)

    draft_pr.open_draft(run, tmp_path, "published")

    client.get.assert_called_once()
    assert written == recorded
