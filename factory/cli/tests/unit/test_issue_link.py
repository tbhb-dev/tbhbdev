import json
from typing import TYPE_CHECKING

from tbhbdev import cli
from tbhbdev.content.issue_client import IssueRef

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_issue_link_replays_legacy_directions_and_supports_new_relations(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    calls: list[tuple[object, ...]] = []

    def fake_link_issue(
        source: object,
        target: object,
        relation: str,
        **kwargs: object,
    ) -> dict[str, object]:
        remove = bool(kwargs.get("remove", False))
        if_version = kwargs.get("if_version")
        dry_run = bool(kwargs.get("dry_run", False))
        calls.append((source, target, relation, remove, if_version, dry_run))
        blocked, blocker = (
            (source, target) if relation == "blocked-by" else (target, source)
        )
        return {
            "action": "remove" if remove else "set",
            "kind": (
                "dependency" if relation in {"blocked-by", "blocking"} else relation
            ),
            "direction": relation,
            "dry_run": dry_run,
            "endpoints": {"source": str(source), "target": str(target)},
            "forward": {"from": str(blocked), "to": str(blocker), "edge": "blocked_by"},
            "inverse": {"from": str(blocker), "to": str(blocked), "edge": "blocking"},
        }

    monkeypatch.setattr("tbhbdev.issue.content.link_issue", fake_link_issue)
    monkeypatch.setattr(
        "tbhbdev.issue.close.pr_repository.origin_repository",
        lambda: "example/demo",
    )

    assert cli.main(["issue", "block", "#7", "--by", "#9", "--dry-run"]) == 0
    by_out = json.loads(capsys.readouterr().out)
    assert cli.main(["issue", "block", "#9", "--blocking", "#7", "--dry-run"]) == 0
    blocking_out = json.loads(capsys.readouterr().out)
    assert by_out["forward"] == blocking_out["forward"]
    assert by_out["inverse"] == blocking_out["inverse"]

    assert (
        cli.main(["issue", "link", "#7", "--duplicate-of", "#9", "--if-version", "2"])
        == 0
    )
    dup_out = json.loads(capsys.readouterr().out)
    assert dup_out["direction"] == "duplicate-of"
    assert calls[-1][2:] == ("duplicate-of", False, 2, False)

    assert cli.main(["issue", "link", "#7", "--pr", "example/demo#12"]) == 0
    pr_out = json.loads(capsys.readouterr().out)
    assert pr_out["direction"] == "pr"


def test_issue_create_links_parent_and_blockers(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = tmp_path / "body.md"
    body.write_text("criteria:\n- First\n", encoding="utf-8")
    created_ref = IssueRef("example", "demo", 15)
    linked: list[tuple[object, object, str]] = []

    def fake_trailer(_env: object) -> str:
        return "agent"

    def fake_validate(*_args: object, **_kwargs: object) -> None:
        return None

    def fake_create(*_args: object, **_kwargs: object) -> IssueRef:
        return created_ref

    def fake_link(
        src: object, tgt: object, rel: str, **_kwargs: object
    ) -> dict[str, object]:
        linked.append((src, tgt, rel))
        return {}

    monkeypatch.setattr("tbhbdev.issue.close.trailer", fake_trailer)
    monkeypatch.setattr("tbhbdev.issue.close.validate_issue", fake_validate)
    monkeypatch.setattr("tbhbdev.issue.content.create_issue", fake_create)
    monkeypatch.setattr("tbhbdev.issue.content.link_issue", fake_link)

    code = cli.main(
        [
            "issue",
            "create",
            "--repo",
            "example/demo",
            "--type",
            "Feature",
            "--title",
            "Operators can link blockers on create",
            "--body-file",
            str(body),
            "--parent",
            "5",
            "--blocked-by",
            "6",
            "--blocked-by",
            "example/other#8",
        ]
    )
    assert code == 0
    assert capsys.readouterr().out.splitlines() == [
        "https://github.com/example/demo/issues/15",
        "15",
    ]
    assert len(linked) == 3
    assert [rel for _, _, rel in linked] == ["parent", "blocked-by", "blocked-by"]
