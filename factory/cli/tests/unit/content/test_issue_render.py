from typing import TYPE_CHECKING

import httpx2
import pytest
from unit.content import snapshot_cases as sc

from tbhbdev.content import issue_render
from tbhbdev.content import issue_snapshot as snap

if TYPE_CHECKING:
    from pathlib import Path

_SCOPE = snap.SnapshotScope("app-cred-1", ("tbhb-dev/alpha",))
_ARGS = ["--repo", "tbhb-dev/alpha"]


def _client(query: str, _variables: dict[str, object]) -> dict[str, object]:
    assert "repository(" in query
    issues: list[object] = [
        sc.snap_issue(2, 'Second "quoted"'),
        sc.snap_issue(1, "First"),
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


def _gateway(monkeypatch: pytest.MonkeyPatch, page: dict[str, object]) -> None:
    def get(url: str, **_: object) -> httpx2.Response:
        return httpx2.Response(200, json=page, request=httpx2.Request("GET", url))

    monkeypatch.setenv("TBHBDEV_EVENT_GATEWAY", "http://gateway.example/")
    monkeypatch.setattr(httpx2, "get", get)


def test_v1_render_writes_the_expected_notes(
    env: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = env / "notes"
    assert issue_render.main([*_ARGS, "--out", str(out)], "tbhbdev issue") == 0
    assert capsys.readouterr().out == "Rendered 2 issue notes.\n"
    tree = _tree(out)
    assert sorted(tree) == ["tbhb-dev/alpha/1.md", "tbhb-dev/alpha/2.md"]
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


def test_v2_a_gap_or_a_backlog_refuses_and_writes_nothing(
    env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    out = env / "notes"
    stale = {"seq": 1, "received_at": "2020-01-01T00:00:00Z"}
    gap: dict[str, object] = {"gap": {"from": 1, "to": 9}, "events": [], "last_seq": 9}
    backlog: dict[str, object] = {"events": [stale], "last_seq": 1}
    for page, message in ((gap, "retention gap"), (backlog, "older than 60 seconds")):
        _gateway(monkeypatch, page)
        assert issue_render.main([*_ARGS, "--out", str(out)], "tbhbdev issue") == 1
        assert message in capsys.readouterr().err
        assert not out.exists()


def test_v3_render_twice_is_identical_with_the_old_directories_unreadable(
    env: Path,
) -> None:
    old = env / ".tbhbdev" / "issues"
    old.mkdir(parents=True)
    (old / "note.md").write_text("keep", encoding="utf-8")
    old.chmod(0o000)
    try:
        for name in ("one", "two"):
            argv = [*_ARGS, "--out", str(env / name)]
            assert issue_render.main(argv, "tbhbdev issue") == 0
    finally:
        old.chmod(0o755)
    assert _tree(env / "one") == _tree(env / "two") != {}
    assert (old / "note.md").read_text(encoding="utf-8") == "keep"


def test_render_refuses_a_directory_with_notes_and_a_missing_snapshot(
    env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    notes = env / "vault"
    notes.mkdir()
    (notes / "1.md").write_text("mine", encoding="utf-8")
    assert issue_render.main([*_ARGS, "--out", str(notes)], "tbhbdev issue") == 1
    assert (notes / "1.md").read_text(encoding="utf-8") == "mine"
    assert "new or empty directory" in capsys.readouterr().err
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(env / "missing.sqlite3"))
    assert issue_render.main([*_ARGS, "--out", str(env / "x")], "tbhbdev issue") == 1
    assert not (env / "missing.sqlite3").exists()
