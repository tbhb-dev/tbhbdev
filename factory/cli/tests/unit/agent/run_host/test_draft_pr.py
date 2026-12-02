"""Describe the state of a build at its fault exit."""

from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock

import pytest

from tbhbdev.agent.run_host import draft_pr
from tbhbdev.pull_request.body import UNFINISHED_MARK

SAVE = "rescue: save failed run work"


def test_title() -> None:
    assert draft_pr.title([SAVE, "fix(x): first", "second"]) == "fix(x): first"
    assert draft_pr.title([SAVE]) == draft_pr.TITLE
    assert draft_pr.title([SAVE, "first"]) == draft_pr.TITLE
    assert draft_pr.title(["feat: " + "a" * 59]) == draft_pr.TITLE
    assert draft_pr.title(["feat: " + "a" * 58]) == "feat: " + "a" * 58


def test_title_refuses_a_scope_the_merge_check_refuses() -> None:
    # `cog verify` rejects a space or tab inside the scope, which the merge
    # check runs on the title even after approval.
    for subject in ("feat(a b): x", "feat(a\tb)!: x", "feat(): x", "feat(x) : y"):
        assert draft_pr.title([subject]) == draft_pr.TITLE
    assert draft_pr.title(["feat(a/b)!: x"]) == "feat(a/b)!: x"


def test_title_is_a_merge_ready_header() -> None:
    for subjects in ([SAVE], [SAVE, "first"], ["a" * 101], ["fix(x): ok", SAVE]):
        title = draft_pr.title(subjects)
        assert draft_pr.HEADER.fullmatch(title)
        assert len(f"{title} (#9999)") <= 72


def test_body() -> None:
    saved = draft_pr.body(124, ["gazelle", "lint"], saved=True).lower()
    unfinished = "the last commit is an automatic save of unfinished work"
    assert saved.startswith(UNFINISHED_MARK.lower())
    assert saved.index("hit the time limit") < saved.index("gazelle, lint")
    assert saved.index("gazelle, lint") < saved.index(unfinished)
    assert saved.index(unfinished) < saved.index("has not passed review")
    for rc in (0, 9, 11, 143):
        other = draft_pr.body(rc, [], saved=False).lower()
        assert f"exit_code={rc}" in other
        assert "no record of a pre-push check" in other
        assert unfinished not in other


def test_open_draft_skips_kept_local_publication() -> None:
    written: list[tuple[str, str]] = []

    def record(name: str, text: str) -> None:
        written.append((name, text))

    run = Mock(files=SimpleNamespace(write=record))
    draft_pr.open_draft(
        run,
        Path("workspace"),
        9,
        "kept local: secret scan found a secret",
    )
    assert written == []


def draft_run(tmp_path: Path, repo: str, head: str, base: str = "aaa") -> Mock:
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
    request = SimpleNamespace(repo=repo, start_ref=None)
    return Mock(files=files, request=request, written=written)


@pytest.mark.parametrize(
    ("head", "base"), [("", ""), ("aaa", "aaa")], ids=["no head", "base only"]
)
def test_open_draft_skips_a_run_without_new_work(
    tmp_path: Path, head: str, base: str
) -> None:
    run = draft_run(tmp_path, "tbhb-dev/tbhbdev", head, base or "aaa")

    draft_pr.open_draft(run, tmp_path, 1, "published")

    assert run.written == []


def test_open_draft_logs_an_unsupported_repository(tmp_path: Path) -> None:
    run = draft_run(tmp_path, "example.com/org/repo", "bbb")

    draft_pr.open_draft(run, tmp_path, 1, "published")

    assert run.written == [
        ("log", "draft pull request: not opened: unsupported repository\n")
    ]


def test_open_draft_stays_quiet_when_the_branch_has_a_pull_request(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run = draft_run(tmp_path, "tbhb-dev/tbhbdev", "bbb")
    run.settings = SimpleNamespace(credentials=[SimpleNamespace(account="a")])
    run.request.account = "a"
    client = Mock()
    client.get.return_value.raise_for_status.return_value.json.return_value = [
        {"number": 1}
    ]
    monkeypatch.setattr(
        draft_pr.httpx2, "Client", Mock(return_value=nullcontext(client))
    )
    monkeypatch.setattr(draft_pr.github_tls, "public_roots", Mock())
    monkeypatch.setattr(draft_pr.credentials, "github_token", Mock(return_value="t"))
    monkeypatch.setattr(draft_pr.push, "publication", MagicMock())

    draft_pr.open_draft(run, tmp_path, 1, "published")

    client.get.assert_called_once()
    assert run.written == []
