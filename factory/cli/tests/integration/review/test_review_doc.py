import json
from dataclasses import replace
from subprocess import CompletedProcess
from typing import TYPE_CHECKING, cast

import pytest

from tbhbdev.guard import secret_scan
from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.prose import lint as lint_review_prose
from tbhbdev.review import review as cli
from tbhbdev.review import review_doc as review
from tbhbdev.review.review_doc import Existing, ReviewDoc
from tbhbdev.support import vale
from tbhbdev.testing.fakes.review_api import FakeAPI
from tbhbdev.testing.fixtures.cue import review_cue as review_cue  # noqa: PLC0414

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture, MockType

pytestmark = pytest.mark.usefixtures("stub_gitleaks")

HEAD = "0123456789abcdef0123456789abcdef01234567"
REPO = "tbhb-dev/tbhbdev"
BODY = """## Summary

A warm cache can return a stale value.

## Findings

- F1: P1 correctness The cache goes stale. Occurs when: a caller saves a new value.

## Verification

- Read the cache.
"""
PREAMBLE = f"""---
schema: 2
repo: {REPO}
pr: 384
head_sha: '{HEAD}'
tier: 2
verdict: NO-GO
run:
  name: review-build
  provider: openai
  model: gpt-6
  variant: a
  host: reviewer.example.org
---
"""
DOC = review.parse(PREAMBLE + BODY)
GO = review.parse(PREAMBLE.replace("NO-GO", "GO") + BODY.replace("P1", "P2"))
KEY = review.marker_id(REPO, 384, DOC.run)
MARKER = f"<!-- tbhb-review v2 {KEY} -->"
IDENTITY = "LLM harness=codex;model=openai:gpt-6;session=sha-256-64:0123456789abcdef"
TRAILER = f"Generated-by: {IDENTITY}"
EXISTING = Existing(942, "reviews[bot]", KEY, "COMMENTED", f"{BODY}\n{MARKER}\n")
PULL = f"repos/{REPO}/pulls/384"
REVIEWS = f"{PULL}/reviews"
PAGE = f"{REVIEWS}?per_page=100&page="
LIVE = {"head": {"sha": HEAD}}
USER = {"login": EXISTING.author}
ROW = {"id": 942, "user": USER, "state": "COMMENTED", "body": MARKER, "commit_id": HEAD}
DECISION_ROW = ROW | {"state": "CHANGES_REQUESTED"}


@pytest.fixture(autouse=True)
def stub_vale(mocker: MockerFixture) -> MockType:
    return mocker.patch.object(pr_prose, "lint", autospec=True, return_value=[])


def flag_secret(scan: MockType) -> None:
    scan.side_effect = secret_scan.FindingRefusal("text", [(3, "canary")])


@pytest.fixture
def posting(mocker: MockerFixture) -> MockType:
    return mocker.patch.object(
        pr_attribution, "posting_value", autospec=True, return_value=IDENTITY
    )


@pytest.mark.parametrize(
    "front", ["", "---\npr: [\n---\n", PREAMBLE.replace("pr: 384", "pr: true")]
)
def test_parse_refuses_malformed_drafts(front: str) -> None:
    with pytest.raises(review.ReviewError):
        review.parse(front + BODY)


def test_render_uses_the_current_marker() -> None:
    assert HEAD not in review.render(DOC)
    assert review.parse_marker(review.render(DOC)) == review.marker_id(
        REPO, 384, DOC.run
    )


def test_is_dismissed() -> None:
    assert review.is_dismissed(replace(EXISTING, state="DISMISSED"))
    assert review.is_dismissed(
        replace(EXISTING, body="SUPERSEDED: stale head\n" + BODY)
    )
    assert not review.is_dismissed(
        replace(EXISTING, state="dismissed", body="Older SUPERSEDED: text")
    )


def test_find_existing_uses_latest_active_match_across_pages() -> None:
    ignored = [
        DECISION_ROW | {"user": {"login": "other"}},
        DECISION_ROW | {"body": ""},
        DECISION_ROW | {"body": f"quoted {MARKER}"},
        DECISION_ROW
        | {"body": MARKER.replace(KEY, review.marker_id(REPO, 385, DOC.run))},
        ROW | {"state": "DISMISSED"},
        DECISION_ROW | {"body": review.render(DOC), "commit_id": "b" * 40},
        ROW,
        ROW | {"state": "APPROVED"},
        DECISION_ROW | {"body": f"SUPERSEDED: reason\n{MARKER}"},
    ]
    first = [DECISION_ROW, *ignored, *([None] * 90)]
    api = FakeAPI(
        first,
        [
            DECISION_ROW | {"id": 22},
            DECISION_ROW | {"id": 23, "body": f"{review.render(DOC)}\n{TRAILER}\n"},
            *ignored,
        ],
    )
    assert (
        review.find_existing(
            api, REPO, 384, HEAD, DOC.run, "Reviews[bot]", state="CHANGES_REQUESTED"
        )
        == 23
    )
    assert api.calls == [("GET", PAGE + "1", None), ("GET", PAGE + "2", None)]


def test_find_existing_refuses_non_list() -> None:
    with pytest.raises(review.ReviewError, match=r"^expected a list of reviews$"):
        review.find_existing(
            FakeAPI({}), REPO, 384, HEAD, DOC.run, EXISTING.author, state="APPROVED"
        )


@pytest.mark.usefixtures("review_cue")
def test_post_refuses_moved_head() -> None:
    api = FakeAPI({"head": {"sha": "f" * 40}})
    with pytest.raises(review.ReviewError, match=r"^pull request head has moved$"):
        review.post(api, DOC, author=EXISTING.author, identity_value=IDENTITY)
    assert api.calls == [("GET", PULL, None)]


@pytest.fixture
def draft(tmp_path: Path, mocker: MockerFixture, posting: MockType) -> Path:
    stem = tmp_path / "review-384"
    mocker.patch.object(cli, "draft_directory", autospec=True, return_value=tmp_path)
    mocker.patch.object(
        pr_repository, "origin_repository", autospec=True, return_value=REPO
    )
    _ = posting
    return stem.with_suffix(".doc.md")


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize(
    ("doc", "response", "expected"),
    [
        (DOC, {"id": 16}, 16),
        (GO, {}, None),
    ],
)
def test_post_and_cli_send_the_verdict_as_event(  # noqa: PLR0913, PLR0917
    doc: ReviewDoc,
    response: object,
    expected: int | None,
    draft: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = f"{review.render(doc)}\n{TRAILER}\n"
    assert review.parse_marker(body) == review.marker_id(REPO, 384, doc.run)
    event = "APPROVE" if doc.verdict == "GO" else "REQUEST_CHANGES"
    calls = [
        ("GET", PULL, None),
        ("GET", PAGE + "1", None),
        ("POST", REVIEWS, {"commit_id": HEAD, "body": body, "event": event}),
    ]
    api = FakeAPI(LIVE, [], response)
    assert review.post(api, doc, author=EXISTING.author, identity_value=IDENTITY) == (
        "posted",
        expected,
    )
    assert api.calls == calls
    api = FakeAPI(USER, LIVE, [], response)
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    draft.with_name("review-384.md").write_text("Invalid standard draft.\n")
    draft.write_text(PREAMBLE.replace("NO-GO", doc.verdict) + doc.body)
    assert cli.main(["check", "384"], "review") == 0
    assert capsys.readouterr() == ("", "")
    assert api.calls == []
    assert cli.main(["post", "384"], "review") == 0
    assert api.calls == [("GET", "user", None), *calls]
    output = "posted\n" if expected is None else f"posted {expected}\n"
    assert capsys.readouterr() == (output, "")


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize(
    ("doc", "state"), [(GO, "APPROVED"), (DOC, "CHANGES_REQUESTED")]
)
def test_cli_can_retry_and_dismiss_a_posted_decision(
    doc: ReviewDoc,
    state: str,
    draft: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    draft.write_text(PREAMBLE.replace("NO-GO", doc.verdict) + doc.body)
    args = ["post", "384", "--author", EXISTING.author]
    api = FakeAPI(LIVE, [], {"id": 942})
    github = mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    assert cli.main(args, "review") == 0
    assert capsys.readouterr() == ("posted 942\n", "")
    payload = api.calls[-1][2]
    assert payload is not None
    row = ROW | {"state": state, "body": payload["body"]}
    api = FakeAPI(LIVE, [row], row, {})
    github.return_value = api
    assert cli.main(args, "review") == 0
    assert capsys.readouterr() == ("exists 942\n", "")
    assert cli.main(["dismiss", "384", "942", "--reason", "stale"], "review") == 0
    assert capsys.readouterr() == ("superseded 942\n", "")
    path = f"{REVIEWS}/942"
    assert api.calls == [
        ("GET", PULL, None),
        ("GET", PAGE + "1", None),
        ("GET", path, None),
        ("PUT", path, {"body": f"SUPERSEDED: stale\n{payload['body']}"}),
    ]


@pytest.mark.usefixtures("review_cue")
def test_cli_posts_a_checked_document_without_vale_config(
    draft: Path, mocker: MockerFixture, stub_vale: MockType
) -> None:
    mocker.patch.object(review.tools, "root", autospec=True, return_value=draft.parent)
    stub_vale.side_effect = lint_review_prose
    api = FakeAPI(LIVE, [], {"id": 16})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    draft.write_text(PREAMBLE + BODY)
    assert cli.main(["check", "384", "--no-lint"], "review") == 0
    assert cli.main(["post", "384", "--author", EXISTING.author], "review") == 0
    assert api.calls[-1][:2] == ("POST", REVIEWS)


def test_lint_post_reports_vale_execution_failure(
    tmp_path: Path, mocker: MockerFixture, stub_vale: MockType
) -> None:
    (tmp_path / vale.VALE_INI).touch()
    mocker.patch.object(review.tools, "root", autospec=True, return_value=tmp_path)
    stub_vale.side_effect = SystemExit("vale not found")

    assert review.lint_post(BODY) == ["Vale could not run: vale not found"]


@pytest.mark.usefixtures("review_cue")
def test_cli_refuses_an_invalid_rendered_review(
    draft: Path,
    mocker: MockerFixture,
    posting: MockType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    draft.write_text(PREAMBLE + BODY)
    posting.return_value = f"{IDENTITY} text"
    api = FakeAPI(LIVE, [], {"id": 16})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    assert cli.main(["check", "384", "--no-lint"], "review") == 0
    assert cli.main(["post", "384", "--author", EXISTING.author], "review") == 1
    assert "Write Verification" in capsys.readouterr().err
    assert api.calls == [("GET", PULL, None), ("GET", PAGE + "1", None)]


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize("event", ["APPROVE", "REQUEST_CHANGES"])
def test_post_cli_uses_draft_event(
    event: str,
    draft: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = GO.body if event == "APPROVE" else BODY
    standard = draft.with_name("review-384.md")
    standard.write_text(
        f"---\npr: 384\ncommit_id: {HEAD.upper()}\nevent: {event}\n---\n{body}"
    )
    api = FakeAPI(LIVE, {"id": 16})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    assert cli.main(["post", "384"], "review") == 0
    assert capsys.readouterr() == ("posted 16\n", "")
    posted_body = f"{body}\n{TRAILER}\n"
    assert api.calls == [
        ("GET", PULL, None),
        ("POST", REVIEWS, {"commit_id": HEAD, "body": posted_body, "event": event}),
    ]


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize(
    ("event", "pr_number", "problem"),
    [
        ("COMMENT", 384, "set event to APPROVE or REQUEST_CHANGES"),
        ("APPROVE", 383, "line 2: frontmatter $.pr: 384 was expected"),
        ("APPROVE", 384, "Vale refused"),
    ],
)
def test_post_cli_refuses_a_draft_without_a_valid_decision(  # noqa: PLR0913, PLR0917
    event: str,
    pr_number: int,
    problem: str,
    draft: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    body = GO.body
    standard = draft.with_name("review-384.md")
    standard.write_text(
        f"---\npr: {pr_number}\ncommit_id: {HEAD}\nevent: {event}\n---\n{body}"
    )
    mocker.patch.object(
        review, "lint_post", autospec=True, return_value=["Vale refused"]
    )
    api = FakeAPI()
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    assert cli.main(["post", "384"], "review") == 1
    assert capsys.readouterr().err.startswith(f"{standard}: {problem}")
    assert api.calls == []


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize(
    "case",
    [
        (None, "posting a review requires a recognized agent session"),
        ("LLM harness=codex", "invalid LLM trailer: model required"),
    ],
)
def test_post_cli_refuses_an_unavailable_or_invalid_identity(
    draft: Path,
    mocker: MockerFixture,
    posting: MockType,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str | None, str],
) -> None:
    value, message = case
    draft.write_text(PREAMBLE + BODY)
    api = FakeAPI(USER, LIVE, [])
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    posting.return_value = value
    assert cli.main(["post", "384"], "review") == 1
    assert capsys.readouterr() == ("", f"{draft}: {message}\n")
    assert api.calls == [
        ("GET", "user", None),
        ("GET", PULL, None),
        ("GET", PAGE + "1", None),
    ]


@pytest.mark.usefixtures("review_cue")
def test_post_cli_exists_and_refusals(
    draft: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    api = FakeAPI(LIVE, [DECISION_ROW], {})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    args = ["post", "384", "--author", EXISTING.author]
    assert cli.main(args, "review") == 1
    standard = draft.with_name("review-384.md")
    assert capsys.readouterr().err.startswith(f"{standard}: ")
    draft.write_text(PREAMBLE + BODY)
    assert cli.main(args, "review") == 0
    assert capsys.readouterr() == ("exists 942\n", "")
    assert api.calls == [("GET", PULL, None), ("GET", PAGE + "1", None)]
    assert cli.main(["post", "384"], "review") == 1
    assert capsys.readouterr() == ("", f"{draft}: GitHub did not return a login\n")
    draft.write_text((PREAMBLE + BODY).replace("pr: 384", "pr: 383"))
    assert cli.main(args, "review") == 1
    assert capsys.readouterr() == ("", f"{draft}: draft must name pull request 384\n")
    draft.write_text((PREAMBLE + BODY).replace("NO-GO", "GO"))
    assert cli.main(args, "review") == 1
    assert capsys.readouterr() == (
        "",
        f"{draft}: Findings: P0 and P1 findings require REQUEST_CHANGES\n",
    )


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            BODY.replace("- Read the cache.", "Read the cache."),
            (
                "Write Verification as one to six unnumbered bullets "
                "of at most 20 words each"
            ),
        ),
        (
            BODY.replace("## Summary", "## Verdict"),
            "Rename Verdict to Summary and give the reasons for the review",
        ),
        (
            BODY + f"\nVERDICT: BLOCK {HEAD}\n",
            "Remove the standalone verdict line from Verification",
        ),
    ],
)
def test_check_and_post_prefer_the_same_document(
    draft: Path,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
    body: str,
    message: str,
) -> None:
    standard = draft.with_name("review-384.md")
    standard.write_text(
        f"---\npr: 384\ncommit_id: {HEAD}\nevent: APPROVE\n---\n{GO.body}"
    )
    api = FakeAPI()
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    check = ["check", "384", "--no-lint"]
    assert cli.main(check, "review") == 0
    draft.write_text(PREAMBLE.replace("pr: 384", "pr: 383") + BODY)
    assert cli.main(check, "review") == 1
    assert capsys.readouterr() == (
        "",
        f"{draft}:1: draft must name pull request 384\n",
    )
    draft.write_text(PREAMBLE + body)
    assert cli.main(["check", "384"], "review") == 1
    first = PREAMBLE.count("\n") + 1
    assert capsys.readouterr() == ("", f"{draft}:{first}: {message}\n")
    assert cli.main(["post", "384", "--author", EXISTING.author], "review") == 1
    assert capsys.readouterr() == ("", f"{draft}: {message}\n")
    draft.write_text(PREAMBLE + BODY)
    assert cli.main(check, "review") == 0
    assert capsys.readouterr() == ("", "")
    assert api.calls == []


@pytest.mark.usefixtures("review_cue")
def test_post_cli_refuses_wrong_repository(
    draft: Path, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    other = "other/tools"
    draft.write_text(PREAMBLE.replace(REPO, other) + BODY)
    api = FakeAPI(USER, LIVE, [], {"id": 16})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    assert cli.main(["post", "384"], "review") == 1
    message = f"draft repo {other} differs from origin repo {REPO}"
    assert capsys.readouterr() == ("", f"{draft}: {message}\n")
    assert api.calls == []


@pytest.mark.parametrize(
    ("code", "stdout", "error", "payload"),
    [
        (0, '{"id": 16}', "", {"event": "COMMENT"}),
        (0, "", "", None),
        (0, "invalid", "GitHub returned invalid JSON", None),
        (-1, '{"id": 16}', "request failed", None),
    ],
)
def test_gh_api(
    code: int,
    stdout: str,
    error: str,
    payload: dict[str, object] | None,
    mocker: MockerFixture,
) -> None:
    def run(args: list[str], *, stdin: str) -> CompletedProcess[str]:
        suffix = ["--input", "-"] if payload is not None else []
        assert args == ["/fake/gh", "api", "--method", "POST", REVIEWS, *suffix]
        assert stdin == (json.dumps(payload) if payload is not None else "")
        return CompletedProcess(args, code, stdout, error + "\n")

    mocker.patch.object(
        cli.tools,
        "find_tool",
        autospec=True,
        side_effect={cli.tools.GH: "/fake/gh"}.__getitem__,
    )
    mocker.patch.object(cli.tools, "run", autospec=True, side_effect=run)
    if error:
        with pytest.raises(review.ReviewError, match=f"^{error}$"):
            cli.GhApi().request("POST", REVIEWS, payload)
    else:
        data = cli.GhApi().request("POST", REVIEWS, payload)
        assert data == json.loads(stdout or "null")


@pytest.mark.parametrize("reason", ["x" * 201, "x\ny", "x\r", MARKER, ""])
def test_dismiss_refuses_invalid_reason(reason: str) -> None:
    api = FakeAPI()
    with pytest.raises(review.ReviewError, match=r"^reason must be one line"):
        review.dismiss(api, REPO, DOC.pr, 942, reason)
    assert api.calls == []


@pytest.mark.parametrize(
    "changes",
    [{"body": ""}, {"state": "PENDING"}],
)
def test_dismiss_refuses_wrong_review(changes: dict[str, str]) -> None:
    api = FakeAPI(ROW | changes)
    with pytest.raises(review.ReviewError, match="expected a submitted review"):
        review.dismiss(api, REPO, DOC.pr, 942, "stale")
    assert api.calls == [("GET", f"{REVIEWS}/942", None)]


def test_dismiss_cli_and_idempotence(
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    reason = "r" * 200
    body = f"SUPERSEDED: {reason}\n{MARKER}"
    api = FakeAPI(ROW, {}, ROW | {"body": body}, ROW | {"state": "DISMISSED"}, {})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    mocker.patch.object(
        pr_repository, "origin_repository", autospec=True, return_value=REPO
    )
    args = ["dismiss", "384", "942", "--reason", reason]
    for _ in range(3):
        assert cli.main(args, "review") == 0
        assert capsys.readouterr() == ("superseded 942\n", "")
    get = ("GET", f"{REVIEWS}/942", None)
    assert api.calls == [get, ("PUT", f"{REVIEWS}/942", {"body": body}), get, get]
    assert cli.main(args, "review") == 1
    assert capsys.readouterr().err.startswith("review 942: expected a submitted review")


@pytest.mark.usefixtures("posting")
def test_reply_cli(mocker: MockerFixture, capsys: pytest.CaptureFixture[str]) -> None:
    api = FakeAPI({"commit_id": HEAD}, {"id": 12})
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    mocker.patch.object(
        pr_repository, "origin_repository", autospec=True, return_value=REPO
    )
    assert cli.main(["reply", "384", "1", "--text", "Retested."], "review") == 0
    assert capsys.readouterr() == ("replied 12\n", "")
    body = (
        "Re review 1 (head 01234567): Retested.\n"
        f"{TRAILER}\n<!-- tbhb-reply v1 review=1 -->"
    )
    assert api.calls == [
        ("GET", f"{REVIEWS}/1", None),
        ("POST", f"repos/{REPO}/issues/384/comments", {"body": body}),
    ]


@pytest.mark.parametrize(
    ("text", "responses", "problem"),
    [
        ("<!-- tbhb-reply v1 review=12 -->", (), "reply text must not contain markers"),
        ("Retested.", ({"commit_id": "invalid"},), "review lacks a 40-hex commit ID"),
        ("Retested.", ({"commit_id": HEAD}, {}), "missing reply comment ID"),
    ],
)
def test_reply_refusals(text: str, responses: tuple[object, ...], problem: str) -> None:
    api = FakeAPI(*responses)
    with pytest.raises(review.ReviewError, match=f"^{problem}$"):
        review.reply(api, (REPO, DOC.pr, 942), text, identity_value=IDENTITY)
    assert len(api.calls) == len(responses)


def test_dismiss_refuses_a_vale_error_before_the_write(mocker: MockerFixture) -> None:
    lint = mocker.patch.object(
        review, "lint_post", autospec=True, return_value=["line 1: Vale refused"]
    )
    api = FakeAPI(ROW)
    with pytest.raises(review.ReviewError, match=r"^line 1: Vale refused$"):
        review.dismiss(api, REPO, DOC.pr, 942, "stale")
    lint.assert_called_once_with("SUPERSEDED: stale")
    assert api.calls == [("GET", f"{REVIEWS}/942", None)]


def test_dismiss_lints_only_the_added_line_not_the_trailer(
    tmp_path: Path, mocker: MockerFixture, stub_vale: MockType
) -> None:
    (tmp_path / vale.VALE_INI).touch()
    mocker.patch.object(review.tools, "root", autospec=True, return_value=tmp_path)

    def semicolon_rule(
        lines: list[str], *_args: object, **_kwargs: object
    ) -> list[tuple[int, str]]:
        return [
            (number, "vale tbhbdev.Semicolons: no semicolons")
            for number, line in enumerate(lines, 1)
            if ";" in line
        ]

    stub_vale.side_effect = semicolon_rule
    body = f"{BODY}\n{TRAILER}\n{MARKER}\n"
    api = FakeAPI(ROW | {"body": body}, {})
    review.dismiss(api, REPO, DOC.pr, 942, "stale")
    assert api.calls == [
        ("GET", f"{REVIEWS}/942", None),
        ("PUT", f"{REVIEWS}/942", {"body": f"SUPERSEDED: stale\n{body}"}),
    ]


def test_reply_refuses_without_an_agent_identity() -> None:
    api = FakeAPI()
    with pytest.raises(review.ReviewError, match="recognized agent session"):
        review.reply(api, (REPO, DOC.pr, 942), "Retested.", identity_value=None)
    assert api.calls == []


def test_reply_refuses_a_vale_error_before_the_write(mocker: MockerFixture) -> None:
    lint = mocker.patch.object(
        review, "lint_post", autospec=True, return_value=["line 1: Vale refused"]
    )
    api = FakeAPI({"commit_id": HEAD})
    with pytest.raises(review.ReviewError, match=r"^line 1: Vale refused$"):
        review.reply(api, (REPO, DOC.pr, 942), "Retested.", identity_value=IDENTITY)
    lint.assert_called_once_with("Re review 942 (head 01234567): Retested.\n")
    assert api.calls == [("GET", f"{REVIEWS}/942", None)]


def test_scan_post_refuses_a_flagged_review_before_any_request(
    stub_gitleaks: MockType,
) -> None:
    flag_secret(stub_gitleaks)
    api = FakeAPI(LIVE)
    with pytest.raises(review.ReviewError, match="rule canary on line 3"):
        review.post(api, DOC, author=EXISTING.author, identity_value=IDENTITY)
    stub_gitleaks.assert_called_once()
    assert api.calls == []


def test_scan_post_refuses_a_flagged_reply_before_any_request(
    stub_gitleaks: MockType,
) -> None:
    flag_secret(stub_gitleaks)
    api = FakeAPI({"commit_id": HEAD})
    with pytest.raises(review.ReviewError, match="rule canary on line 3"):
        review.reply(api, (REPO, DOC.pr, 942), "Retested.", identity_value=IDENTITY)
    assert api.calls == []


def test_scan_post_refuses_a_flagged_dismissal_before_any_request(
    stub_gitleaks: MockType,
) -> None:
    flag_secret(stub_gitleaks)
    api = FakeAPI(ROW)
    with pytest.raises(review.ReviewError, match="rule canary on line 3"):
        review.dismiss(api, REPO, DOC.pr, 942, "stale")
    assert api.calls == []


@pytest.mark.usefixtures("review_cue")
def test_scan_post_refuses_a_flagged_event_draft_before_any_request(
    draft: Path,
    mocker: MockerFixture,
    stub_gitleaks: MockType,
    capsys: pytest.CaptureFixture[str],
) -> None:
    flag_secret(stub_gitleaks)
    standard = draft.with_name("review-384.md")
    standard.write_text(
        f"---\npr: 384\ncommit_id: {HEAD}\nevent: APPROVE\n---\n{GO.body}"
    )
    api = FakeAPI()
    mocker.patch.object(cli, "GhApi", autospec=True, return_value=api)
    assert cli.main(["post", "384"], "review") == 1
    assert "rule canary on line 3" in capsys.readouterr().err
    assert api.calls == []


@pytest.mark.parametrize(
    "failure",
    [
        SystemExit("gitleaks not found"),
        OSError("exec format error"),
    ],
)
def test_scan_post_refuses_when_the_scanner_fails(
    failure: BaseException, stub_gitleaks: MockType
) -> None:
    stub_gitleaks.side_effect = failure
    api = FakeAPI({"commit_id": HEAD})
    with pytest.raises(review.ReviewError, match=r"gitleaks not found|cannot scan"):
        review.reply(api, (REPO, DOC.pr, 942), "Retested.", identity_value=IDENTITY)
    assert api.calls == []


def test_scan_post_refuses_when_the_scanner_is_missing() -> None:
    cast("MockType", pr_tools.find_tool).side_effect = SystemExit("no gitleaks")
    api = FakeAPI({"commit_id": HEAD})
    with pytest.raises(review.ReviewError, match="no gitleaks"):
        review.reply(api, (REPO, DOC.pr, 942), "Retested.", identity_value=IDENTITY)
    assert api.calls == []


@pytest.mark.usefixtures("review_cue")
def test_check_scans_a_schema_two_document_body(
    draft: Path, stub_gitleaks: MockType, capsys: pytest.CaptureFixture[str]
) -> None:
    draft.write_text(PREAMBLE + BODY)
    flag_secret(stub_gitleaks)
    assert cli.main(["check", "384", "--no-lint"], "review") == 1
    line = PREAMBLE.count("\n") + 3
    assert capsys.readouterr() == ("", f"{draft}:{line}: gitleaks: rule canary\n")
    assert stub_gitleaks.call_args.args[0] == BODY
    assert stub_gitleaks.call_args.kwargs["visibility"] == ""
