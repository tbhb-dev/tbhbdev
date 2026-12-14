import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import cli
from tbhbdev.issue import command as issue

if TYPE_CHECKING:
    from pathlib import Path


def test_list_by_plan_ranks_members_and_keeps_memberships(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    plans = [{"a": 2, "b": 1}, {"a": 1}, {"b": 5}]
    rows = [{"id": str(n), "plan_positions": p} for n, p in enumerate(plans)]
    (tmp_path / "s.json").write_text(json.dumps({"issues": rows}), encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path / "s.json"))

    assert cli.main(["issue", "list", "--json", "--plan", "a"]) == 0

    out = json.loads(capsys.readouterr().out)["issues"]
    ranked = [(i["id"], i["rank"], i["plan_positions"]) for i in out]
    assert ranked == [("1", 1, plans[1]), ("0", 2, plans[0])]


@pytest.mark.parametrize(
    ("argv", "snapshot"),
    [
        (["--repo", "owner/repo"], False),
        (["--offline"], True),
        (["--snapshot"], True),
        (["--cursor", "snap:abc"], False),
        (["--fresh"], False),
        (["--include", "notes"], False),
        (["--state", "open"], False),
    ],
)
def test_list_plan_rejects_github_and_sqlite_routes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    snapshot: bool,
) -> None:
    store = tmp_path / "s.json"
    store.write_text(json.dumps({"issues": []}), encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))
    if snapshot:
        monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(tmp_path / "snap.sqlite"))

    def _no_read(*_args: object, **_kwargs: object) -> None:
        pytest.fail("backend read attempted")

    for name in ("_repositories", "_read_github_issues", "run_snapshot_read"):
        monkeypatch.setattr(f"tbhbdev.content.issue.read.{name}", _no_read)

    code = issue.main(["list", "--plan", "a", *argv], "tbhbdev issue")

    captured = capsys.readouterr()
    assert code == 64
    assert captured.out == ""
    assert "--plan requires the local JSON issue store" in captured.err


@pytest.mark.parametrize(("plan", "member"), [("a", ("3", 2)), ("b", ("2", 5))])
def test_list_by_plan_paginates_ranked_members(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    plan: str,
    member: tuple[str, int],
) -> None:
    plans = [{"a": 3, "b": 4}, {"a": 1}, {"b": 5}, {"a": 2}]
    rows = [{"id": str(n), "plan_positions": p} for n, p in enumerate(plans)]
    (tmp_path / "s.json").write_text(json.dumps({"issues": rows}), encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path / "s.json"))

    argv = ["list", "--json", "--plan", plan, "--limit", "1", "--cursor", "1"]
    assert issue.main(argv, "tbhbdev issue") == 0

    out = json.loads(capsys.readouterr().out)["issues"]
    assert [(i["id"], i["rank"]) for i in out] == [member]


def test_list_layers_plan_members_before_alias_filtering(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    rows = [
        {
            "id": "add",
            "state": "open",
            "title": "Add a command",
            "plan_positions": {"p": 1},
            "blocked_by": ["prepare"],
            "fields": {"aliases": ["old-add"]},
        },
        {"id": "prepare", "plan_positions": {"p": 2}},
        {"id": "board", "plan_positions": {"q": 1}},
    ]
    store = tmp_path / "issues.json"
    store.write_text(json.dumps({"issues": rows}), encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(store))

    base = ["issue", "list", "--plan", "p", "--layers"]
    assert cli.main([*base, "--json"]) == 0
    result = json.loads(capsys.readouterr().out)["issues"]
    assert [(row["id"], row["rank"], row["layer"]) for row in result] == [
        ("add", 1, 1),
        ("prepare", 2, 0),
    ]
    assert cli.main([*base, "--alias", "old-add"]) == 0
    assert capsys.readouterr().out == "add\topen\tAdd a command\t1\n"


@pytest.mark.parametrize(
    ("store", "error"),
    [
        ({"incomplete": True, "issues": [{"id": "a"}]}, "issue snapshot is incomplete"),
        ({"issues": [{"id": "a"}, {"id": "a"}]}, "requires unique"),
        ({"issues": [{"id": "a", "blocked_by": ["a"]}]}, "dependency cycle"),
    ],
)
def test_list_refuses_incomplete_or_invalid_layers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    store: dict[str, object],
    error: str,
) -> None:
    (tmp_path / "issues.json").write_text(json.dumps(store), encoding="utf-8")
    monkeypatch.setenv("TBHBDEV_ISSUE_STORE", str(tmp_path / "issues.json"))

    assert cli.main(["issue", "list", "--layers", "--json"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert error in captured.err


def test_layers_require_the_local_store(capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["issue", "list", "--layers", "--fresh"]) == 64
    assert "--layers requires the local JSON issue store" in capsys.readouterr().err
