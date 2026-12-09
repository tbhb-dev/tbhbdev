import argparse
import json
import sqlite3
from contextlib import closing
from typing import TYPE_CHECKING
lazy from pathlib import Path

import httpx2
import pytest

from tbhbdev.content.issue import restore as issue_render
from tbhbdev.content.issue import snapshot as snap
from tbhbdev.content.model import Refused
from tbhbdev.testing.fakes import snapshot_graphql as sc

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
_REPOS = ["tbhb-dev/alpha"]


def _client(query: str, _variables: dict[str, object]) -> dict[str, object]:
    assert "repository(" in query
    issues: list[object] = [
        sc.snap_issue(3, "Typed", issue_type="Bug"),
        sc.snap_issue(2, 'Second "quoted"'),
        sc.snap_issue(1, "First") | {"comments": sc.sp([{"id": "IC_1", "body": "Hi"}])},
    ]
    return sc.snap_repo(issues)


@pytest.fixture(name="env")
def _env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "snapshot.sqlite3"
    snap.IssueSnapshotStore(path, _SCOPE).bootstrap(sc.SnapClient(_client))
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(path))
    monkeypatch.setenv("TBHBDEV_SNAPSHOT_CREDENTIAL", "app-cred-1")
    monkeypatch.delenv("TBHBDEV_EVENT_GATEWAY", raising=False)
    monkeypatch.chdir(tmp_path)
    return tmp_path


def _tree(root: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(root)): path.read_bytes()
        for path in sorted(root.rglob("*.md"))
    }


def _gateway(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, page: dict[str, object]
) -> None:
    def get(url: str, **_: object) -> httpx2.Response:
        return httpx2.Response(200, json=page, request=httpx2.Request("GET", url))

    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY", "http://gateway.example/")
    mocker.patch.object(httpx2, "get", autospec=True, side_effect=get)


def test_render_writes_markdown_and_comments(env: Path) -> None:
    out = env / "notes"
    assert issue_render.render(_REPOS, out) == 3
    tree = _tree(out)
    assert sorted(tree) == [f"tbhb-dev/alpha/{n}.md" for n in (1, 2, 3)]
    assert tree["tbhb-dev/alpha/2.md"].decode() == (
        "---\n"
        'address: "tbhb-dev/alpha#2"\n'
        'title: "Second \\"quoted\\""\n'
        'state: "open"\n'
        "type: null\n"
        "labels: []\n"
        "fields: {}\n"
        'graph: {"blocked_by": [], "parent": null, "sub_issues": []}\n'
        "updated_at: null\n"
        "---\n\n\n"
    )
    assert 'type: "Bug"\n' in tree["tbhb-dev/alpha/3.md"].decode()
    assert (
        tree["tbhb-dev/alpha/1.md"].decode().endswith("---\n\n\n\n## Comment\n\nHi\n")
    )


def test_render_a_legacy_row_without_type_writes_null_and_keeps_typed_rows(
    env: Path,
) -> None:
    with closing(sqlite3.connect(env / "snapshot.sqlite3")) as conn, conn:
        for number in (2, 3):
            key = ("issue", f"tbhb-dev/alpha#{number}")
            raw = conn.execute(
                "SELECT row_json FROM snapshot_rows WHERE kind = ? AND row_key = ?",
                key,
            ).fetchone()
            row = json.loads(raw[0])
            if number == 2:
                row.pop("type")
                conn.execute(
                    "UPDATE snapshot_rows SET row_json = ? "
                    "WHERE kind = ? AND row_key = ?",
                    (json.dumps(row), *key),
                )
            else:
                assert row["type"] == "Bug"
    out = env / "notes"
    assert issue_render.render(_REPOS, out) == 3
    tree = _tree(out)
    legacy = tree["tbhb-dev/alpha/2.md"].decode().splitlines()
    assert legacy[:6] == [
        "---",
        'address: "tbhb-dev/alpha#2"',
        'title: "Second \\"quoted\\""',
        'state: "open"',
        "type: null",
        "labels: []",
    ]
    typed = tree["tbhb-dev/alpha/3.md"].decode().splitlines()
    assert typed[4] == 'type: "Bug"'


@pytest.mark.parametrize(
    ("page", "message"),
    [
        (
            {"gap": {"from": 1, "to": 9}, "events": [], "last_seq": 9},
            "retention gap",
        ),
        (
            {
                "events": [{"seq": 1, "received_at": "2020-01-01T00:00:00Z"}],
                "last_seq": 1,
            },
            "older than 60 seconds",
        ),
    ],
)
def test_a_gap_or_a_backlog_refuses_and_writes_nothing(
    env: Path,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
    page: dict[str, object],
    message: str,
) -> None:
    out = env / "notes"
    _gateway(mocker, monkeypatch, page)
    with pytest.raises(Refused, match=message):
        issue_render.render(_REPOS, out)
    assert not out.exists()


def test_a_gateway_that_keeps_up_lets_render_write(
    env: Path, mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gateway(mocker, monkeypatch, {"events": [], "last_seq": 0})
    assert issue_render.render(_REPOS, env / "notes") == 3


def test_render_twice_is_identical_with_the_old_directories_unreadable(
    env: Path,
) -> None:
    old = env / ".tbhbdev" / "issues"
    old.mkdir(parents=True)
    (old / "note.md").write_text("keep", encoding="utf-8")
    old.chmod(0o000)
    try:
        for name in ("one", "two"):
            assert issue_render.render(_REPOS, env / name) == 3
    finally:
        old.chmod(0o755)
    assert _tree(env / "one") == _tree(env / "two") != {}
    assert (old / "note.md").read_text(encoding="utf-8") == "keep"


def test_render_refuses_a_directory_with_notes_and_a_missing_snapshot(
    env: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    notes = env / "vault"
    notes.mkdir()
    (notes / "1.md").write_text("mine", encoding="utf-8")
    with pytest.raises(Refused, match="new or empty directory"):
        issue_render.render(_REPOS, notes)
    assert (notes / "1.md").read_text(encoding="utf-8") == "mine"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(env / "missing.sqlite3"))
    with pytest.raises(Refused, match="no issue snapshot"):
        issue_render.render(_REPOS, env / "x")
    assert not (env / "missing.sqlite3").exists()


def test_the_render_verb_reports_the_note_count(env: Path) -> None:
    parser = argparse.ArgumentParser()
    issue_render.add_render(parser.add_subparsers().add_parser)
    args = parser.parse_args(["render", "--repo", _REPOS[0], "--out", str(env / "v")])
    assert args.handler(args) == "Rendered 3 issue notes."
