import pytest

from tbhbdev import issue_status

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
