import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from tbhbdev import cli, issue_status

LEGACY_NOTES = (
    issue_status.LegacyNote("open", "Feature", "Open"),
    issue_status.LegacyNote("unverified", "Chore", "Unverified"),
    issue_status.LegacyNote("verified-gap", "Feature", "Verified"),
    issue_status.LegacyNote("verified-ready", "Feature", "Verified", ready=True),
    issue_status.LegacyNote("done-merged", "Feature", "Done", merged_pr=True),
    issue_status.LegacyNote("done-bare", "Feature", "Done"),
    issue_status.LegacyNote("proposal", "Decision", "Proposed"),
)


def test_legacy_status_mapping_and_receipt() -> None:
    mapped, receipt = issue_status.map_statuses(LEGACY_NOTES)

    assert {m.id: m.work_status for m in mapped} == {
        "open": "Draft",
        "unverified": "Draft",
        "verified-gap": "Draft",
        "verified-ready": "Ready",
        "done-merged": "Merged",
        "done-bare": "Draft",
        "proposal": "Draft",
    }
    assert all(m.reason for m in mapped)
    assert receipt == {
        "open": "Open",
        "unverified": "Unverified",
        "verified-gap": "Verified",
        "verified-ready": "Verified",
        "done-merged": "Done",
        "done-bare": "Done",
        "proposal": "Proposed",
    }


def test_decision_check_lists_proposed() -> None:
    assert issue_status.proposed_decisions(LEGACY_NOTES) == ["proposal"]


def test_unverified_defect_is_not_mapped() -> None:
    note = issue_status.LegacyNote("bug", "Defect", "Unverified")

    with pytest.raises(ValueError, match="Unverified Defect"):
        issue_status.map_statuses([note])


def test_check_maps_legacy_statuses_and_emits_receipt(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "legacy.md"
    source.write_text(
        """### init
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports
status: Open

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: init
status: Verified

### feat-ready
type: Feature
title: Operators can schedule weekly reports
criteria:
- Operators choose a weekday
- Reports arrive that weekday
parent: epic
status: Verified
ready: true

### feat-merged
type: Feature
title: Teams can export weekly reports
criteria:
- Teams select export format
- Reports export cleanly
parent: epic
status: Done
merged-pr: true

### feat-done-bare
type: Feature
title: Teams can archive weekly reports
criteria:
- Teams select archive action
- Reports move to archive
parent: epic
status: Done

### chore-unverified
type: Chore
title: Clean up stale report drafts
criteria:
- Stale drafts are removed
status: Unverified

### proposal
type: Decision
title: Adopt weekly report schedule
status: Proposed
""",
        encoding="utf-8",
    )
    entries = set(tmp_path.iterdir())
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["checked"] == 7
    mappings = {entry["id"]: entry for entry in report["mappings"]}
    assert {k: v["work_status"] for k, v in mappings.items()} == {
        "init": "Draft",
        "epic": "Draft",
        "feat-ready": "Ready",
        "feat-merged": "Merged",
        "feat-done-bare": "Draft",
        "chore-unverified": "Draft",
        "proposal": "Draft",
    }
    assert all(v["reason"] for v in mappings.values())
    assert report["receipt"] == {
        "init": "Open",
        "epic": "Verified",
        "feat-ready": "Verified",
        "feat-merged": "Done",
        "feat-done-bare": "Done",
        "chore-unverified": "Unverified",
        "proposal": "Proposed",
    }
    assert report["proposed_decisions"] == ["proposal"]
    assert set(tmp_path.iterdir()) == entries


def test_check_mixed_status_and_status_free_blocks(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    source = tmp_path / "mixed.md"
    source.write_text(
        """### init
type: Initiative
title: Reports reach every team
criteria:
- People receive their reports

### epic
type: Epic
title: Weekly report delivery
criteria:
- Weekly reports arrive on Monday
parent: init
status: Verified
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(source), "--check"]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    report = json.loads(captured.out)
    assert report["checked"] == 2
    assert len(report["mappings"]) == 1
    assert report["mappings"][0]["id"] == "epic"
    assert report["mappings"][0]["work_status"] == "Draft"
    assert report["mappings"][0]["reason"]
    assert report["receipt"] == {"epic": "Verified"}
    assert report["proposed_decisions"] == []


def test_check_refuses_unverified_defect_and_malformed_booleans(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    defect_file = tmp_path / "defect.md"
    defect_file.write_text(
        """### bug
type: Defect
title: Reports fail when exported on Monday
criteria:
- Export succeeds on Monday
status: Unverified
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(defect_file), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Refused bug:" in captured.err
    assert "Unverified Defect" in captured.err

    bool_file = tmp_path / "bad_bool.md"
    bool_file.write_text(
        """### feat
type: Chore
title: Clean up stale report drafts
criteria:
- Stale drafts are removed
status: Verified
ready: yes

### other
type: Chore
title: Archive old report drafts
criteria:
- Old drafts are archived
status: Done
merged-pr: 1
""",
        encoding="utf-8",
    )
    assert cli.main(["issue", "import", str(bool_file), "--check"]) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "Refused feat: ready must be true or false" in captured.err
    assert "Refused other: merged-pr must be true or false" in captured.err


def test_live_issue_reads(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = Path(__file__).with_name("testdata") / "issue_reads.json"
    fixture = json.loads(path.read_text(encoding="utf-8"))
    replies: dict[str, dict[str, object]] = fixture["replies"]
    cases: list[
        tuple[list[str], str, int, object, str, list[tuple[str, str, object]]]
    ] = fixture["cases"]

    def graphql(_client: object, query: str, variables: object) -> dict[str, object]:
        field, reply, expected = next(responses)
        assert field in query
        assert expected is None or variables == expected
        if reply == "unavailable":
            raise OSError
        return replies[reply]

    monkeypatch.setattr("tbhbdev.content.issue_client.GitHubClient.graphql", graphql)
    for argv, repo, status, stdout, stderr, requests in cases:

        def gh(_argv: list[str], repo: str = repo) -> SimpleNamespace:
            return SimpleNamespace(returncode=0, stdout=repo)

        monkeypatch.setattr("tbhbdev.pull_request.close.gh", gh)
        responses = iter(requests)
        assert cli.main(["issue", *argv]) == status, argv
        output = capsys.readouterr()
        actual = json.loads(output.out) if isinstance(stdout, dict) else output.out
        assert (actual, output.err) == (stdout, stderr), argv
        assert next(responses, None) is None, argv
