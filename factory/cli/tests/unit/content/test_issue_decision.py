import json
from typing import TYPE_CHECKING, cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cli, issue
from tbhbdev.content.issue import work_notes
from tbhbdev.content.issue_client import IssueRef

if TYPE_CHECKING:
    from tbhbdev.content.issue.decision_validity import Change
    from tbhbdev.content.issue_client import Client

RULING = "example/demo#7"
SUCCESSOR = "example/demo#9"
_WHEN = ["--effective", "2026-12-01", "--reason", "clearer", "--request-id", "req-1"]


@pytest.mark.parametrize(
    ("argv", "successor"),
    [
        (["supersede", RULING, "--by", SUCCESSOR], 9),
        (["amend", RULING, "--by", SUCCESSOR], 9),
        (["withdraw", RULING], None),
        (["expire", RULING], None),
    ],
)
def test_decision_verbs_pass_one_change_to_the_content_layer(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    argv: list[str],
    successor: int | None,
) -> None:
    seen: list[Change] = []

    def change_decision(change: Change) -> dict[str, object]:
        seen.append(change)
        return {"request_id": change.request_id}

    mocker.patch.object(
        issue.content, "change_decision", autospec=True, side_effect=change_decision
    )
    assert cli.main(["issue", *argv, *_WHEN]) == 0
    (change,) = seen
    assert (change.verb, change.ruling.number, change.reason) == (
        argv[0],
        7,
        "clearer",
    )
    assert (change.successor.number if change.successor else None) == successor
    assert (change.effective.isoformat(), change.request_id) == ("2026-12-01", "req-1")
    assert json.loads(capsys.readouterr().out) == {"request_id": "req-1"}


@pytest.mark.parametrize(
    ("argv", "code"),
    [
        (["supersede", RULING, *_WHEN], 64),
        (["withdraw", RULING, "--by", SUCCESSOR, *_WHEN], 64),
        (["withdraw", "7", *_WHEN], 64),
        (["withdraw", RULING, "--effective", "soon", "--reason", "x"], 64),
        (["amend", RULING, "--by", RULING, *_WHEN], 1),
    ],
)
def test_decision_verbs_refuse_bad_input_before_any_write(
    mocker: MockerFixture, argv: list[str], code: int
) -> None:
    def refuse(change: object) -> dict[str, object]:
        raise issue.content.Refused(str(change))

    mocker.patch.object(
        issue.content, "change_decision", autospec=True, side_effect=refuse
    )
    assert cli.main(["issue", *argv]) == code


class _Pages:
    def __init__(self, *pages: object) -> None:
        self.pages = list(pages)
        self.paths: list[str] = []

    def rest(self, method: str, path: str) -> object:
        assert method == "GET"
        self.paths.append(path)
        return self.pages.pop(0)


def test_find_comment_by_marker_pages_until_a_match_or_a_short_page() -> None:
    ref = IssueRef("example", "demo", 7)
    other = {"id": 1, "body": "other"}
    wanted = {"id": 2, "body": "marked"}
    paged = _Pages([other] * 100, [other, wanted])
    assert (
        work_notes.find_comment_by_marker(cast("Client", paged), ref, "marked")
        == wanted
    )
    assert paged.paths[-1].endswith("per_page=100&page=2")

    short = _Pages([other])
    assert (
        work_notes.find_comment_by_marker(cast("Client", short), ref, "marked") is None
    )

    broken = _Pages({})
    with pytest.raises(TypeError, match="could not read issue comments"):
        work_notes.find_comment_by_marker(cast("Client", broken), ref, "marked")
