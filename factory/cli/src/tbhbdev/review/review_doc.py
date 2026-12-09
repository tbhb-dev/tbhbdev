"""Parse, validate, and render review documents for the review App."""

import re
import subprocess  # nosec B404
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import TYPE_CHECKING, Literal, Protocol, cast

from tbhbdev.content_review import check_review
from tbhbdev.guard import secret_scan
from tbhbdev.identity import trailers as identity_trailers
from tbhbdev.identity.commit import grammar as identity_commit_grammar
from tbhbdev.pull_request import frontmatter
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.review import review_inline
from tbhbdev.support import tools

if TYPE_CHECKING:
    from collections.abc import Callable

type Tier = Literal[0, 1, 2]
type Verdict = Literal["GO", "NO-GO"]
type Variant = Literal["a", "b"]
type _ReviewRow = dict[str, dict[str, object] | str | int] | None
type _Pull = dict[str, dict[str, object]] | None

_HEAD = re.compile(r"[0-9a-f]{40}")
_MARKER_V2 = re.compile(r"^<!-- tbhb-review v2 ([0-9a-f]{64}) -->$", re.MULTILINE)
_PAGE_SIZE = 100
_MARKER_SYNTAX = re.compile(r"<!--\s*tbhb-(?:review|reply)\b", re.IGNORECASE)
_REASON_LIMIT = 200


class ReviewError(ValueError):
    """A review document or operation was refused."""


@dataclass(frozen=True)
class ReviewDoc:
    repo: str
    pr: int
    head_sha: str
    run: str
    verdict: Verdict
    body: str
    metadata: dict[str, object]


@dataclass(frozen=True)
class Marker:
    """Identify one run's review of one pull request head."""

    repo: str
    pr: int
    head_sha: str
    run: str


@dataclass(frozen=True)
class Existing:
    id: int
    author: str
    marker: str
    state: str
    body: str


@dataclass(frozen=True)
class ReviewSubmission:
    path: str
    commit: str
    body: str
    event: str
    metadata: dict[str, object] | None = None


class ReviewAPI(Protocol):
    def request(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> object: ...


LINT_PATH = Path(".github") / "PULL_REQUEST_REVIEW_DRAFT.md"


def lint_post(body: str) -> list[str]:
    """Run the repository's Vale rules before posting if configured."""
    try:
        if not (tools.root() / pr_prose.VALE_INI).exists():
            return []
        problems = pr_prose.lint(
            body.splitlines(),
            1,
            path=LINT_PATH,
            vale_only=True,
            drop=frozenset(),
        )
    except (OSError, SystemExit) as exc:
        return [f"Vale could not run: {exc}"]
    return [
        f"line {line}: {message}"
        for line, message in problems
        if not message.startswith(("vale Vale.Spelling:", "vale Vale.Terms:"))
    ]


def scan_post(text: str, what: str) -> None:
    """Refuse text that gitleaks flags, or that a missing scanner cannot clear.

    The scan runs under the full private config: the visibility of the
    repository the review goes to is not known here.

    Raises:
        ReviewError: gitleaks flags the text, or the scan cannot run.
    """
    try:
        secret_scan.scan(
            text,
            what,
            root=tools.root(),
            gitleaks=tools.find_tool("gitleaks", unwrapped=True),
            visibility="",
        )
    except SystemExit as exc:
        raise ReviewError(str(exc)) from None
    except OSError, UnicodeError, subprocess.TimeoutExpired:
        message = f"cannot scan {what} for secrets"
        raise ReviewError(message) from None


def parse(text: str) -> ReviewDoc:
    """Read a review document with run details in YAML frontmatter."""
    try:
        fields, body = frontmatter.parse_frontmatter(text.replace("\r\n", "\n"))
    except LookupError, OverflowError, RecursionError, ValueError:
        message = "invalid review frontmatter"
        raise ReviewError(message) from None
    match cast("_ReviewRow", fields):
        case {
            "repo": str(repo),
            "pr": int(number),
            "head_sha": str(head),
            "run": {"name": str(run)},
            "verdict": ("GO" | "NO-GO") as verdict,
        } if type(number) is int:
            return ReviewDoc(
                repo,
                number,
                head,
                run,
                verdict,
                body,
                cast("dict[str, object]", fields),
            )
        case _:
            message = "expected repo, integer pr, head_sha, run name, and GO or NO-GO"
            raise ReviewError(message)


def marker_id(repo: str, number: int, run: str) -> str:
    """Hash the run key for deduplication within the pull request."""
    return sha256(f"{repo}#{number} {run}".encode()).hexdigest()


def render(doc: ReviewDoc) -> str:
    """Render the body to post with its deduplication marker."""
    marker = marker_id(doc.repo, doc.pr, doc.run)
    prose = doc.body.strip("\n")
    return f"{prose}\n\n<!-- tbhb-review v2 {marker} -->\n"


def parse_marker(body: str) -> str | None:
    """Read the posted review marker."""
    text = body.replace("\r\n", "\n")
    before, _, last = text.rstrip().rpartition("\n")
    if last.startswith(f"{identity_trailers.KEY_GEN}: LLM "):
        last = before.rstrip().rpartition("\n")[2]
    if matched := _MARKER_V2.fullmatch(last):
        return matched[1]
    return None


def is_dismissed(existing: Existing) -> bool:
    """Check whether GitHub dismissed the review or the App superseded it."""
    return _dismissed(existing.state, existing.body)


def _dismissed(state: str, body: str) -> bool:
    return state == "DISMISSED" or body.startswith("SUPERSEDED:")


def _active_id(entry: object, expected: Marker, author: str, state: str) -> int | None:
    # The mapping pattern checks the API response at runtime.
    match cast("_ReviewRow", entry):  # pragma: no mutate -- cast is a runtime no-op
        case {
            "id": int(review_id),
            "user": {"login": str(login)},
            "body": str(body),
            "state": str(actual_state),
            "commit_id": str(head),
        } if actual_state == state and (key := parse_marker(body)) is not None:
            existing = Existing(review_id, login, key, state, body)
            same_marker = (
                existing.marker == marker_id(expected.repo, expected.pr, expected.run)
                and head == expected.head_sha
            )
            same_author = existing.author.casefold() == author.casefold()
            if same_marker and same_author and not is_dismissed(existing):
                return existing.id
        case _:  # pragma: no mutate -- falls through to the same return
            pass
    return None


def find_existing(  # noqa: PLR0913, PLR0917
    api: ReviewAPI,
    repo: str,
    pr: int,
    head_sha: str,
    run: str,
    author: str,
    *,
    state: str,
) -> int | None:
    """Page through GET /repos/{repo}/pulls/{pr}/reviews?per_page=100.

    Return the ID of the newest active review with the matching author, marker,
    and decision state, or None if none match.
    """
    expected = Marker(repo, pr, head_sha, run)
    newest = None
    page = 1
    while True:
        path = f"repos/{repo}/pulls/{pr}/reviews?per_page={_PAGE_SIZE}&page={page}"
        reviews = api.request("GET", path)
        if not isinstance(reviews, list):
            message = "expected a list of reviews"
            raise ReviewError(message)
        # GitHub returns reviews in chronological order.
        entries = cast("list[object]", reviews)  # pragma: no mutate -- runtime no-op
        for entry in entries:
            if (matched := _active_id(entry, expected, author, state)) is not None:
                newest = matched
        if len(reviews) < _PAGE_SIZE:
            return newest
        page += 1


def check_head(api: ReviewAPI, path: str, commit: str) -> None:
    """Refuse a draft for a head that is no longer current."""
    live = api.request("GET", path)
    match cast("_Pull", live):  # pragma: no mutate -- runtime no-op
        case {"head": {"sha": head}} if head == commit:
            return
        case _:
            message = "pull request head has moved"
            raise ReviewError(message)


def send_review(api: ReviewAPI, review: ReviewSubmission) -> int | None:
    """Submit the review and return the ID if provided."""
    return submit_review(
        api.request,
        review,
        compare=lambda url: api.request("GET", url),
        warn=lambda message: print(message, file=sys.stderr),
    )


def submit_review(
    request: Callable[[str, str, dict[str, object] | None], object],
    review: ReviewSubmission,
    *,
    compare: Callable[[str], object],
    warn: Callable[[str], None],
) -> int | None:
    """Submit the body and any inline findings in one review."""
    diff = None
    findings = review_inline.findings(review.body)
    if any(finding.location for finding in findings):
        try:
            pull = cast("dict[str, dict[str, str]]", request("GET", review.path, None))
            base = pull["base"]["sha"]
            repository = review.path.rpartition("/pulls/")[0]
            # Pin the comparison to the judged commit even if the PR head moves.
            diff = compare(f"{repository}/compare/{base}...{review.commit}?per_page=1")
        except (ReviewError, KeyError, TypeError) as exc:
            warn(f"inline comments skipped: {exc}")
    body, comments = review_inline.render(review.body, findings, diff)
    if problems := check_review(
        body, metadata=review.metadata, event=review.event, posted=True
    ):
        raise ReviewError("\n".join(problems))
    payload: dict[str, object] = {
        "commit_id": review.commit,
        "body": body,
        "event": review.event,
    }
    if comments:
        payload["comments"] = comments
    result = request("POST", f"{review.path}/reviews", payload)
    match cast("dict[str, object] | None", result):  # pragma: no mutate -- cast
        case {"id": int(review_id)}:
            return review_id
        case _:
            return None


def attribution(value: str | None) -> str:
    """Validate the posting session's identity and format its trailer."""
    if value is None:
        message = "posting a review requires a recognized agent session"
        raise ReviewError(message)
    if why := identity_commit_grammar.check_value(value):
        message = f"invalid LLM trailer: {why}"
        raise ReviewError(message)
    return f"{identity_trailers.KEY_GEN}: {value}"


def post(
    api: ReviewAPI, doc: ReviewDoc, *, author: str, identity_value: str | None
) -> tuple[Literal["posted", "exists"], int | None]:
    """Post the schema 2 verdict as a GitHub review event after validation.

    Return ("exists", id) if the author already posted the matching decision.
    Accept the race between concurrent posts without a lock.
    """
    problems = check_review(doc.body, metadata=doc.metadata)
    if problems := problems or lint_post(doc.body):
        raise ReviewError("\n".join(problems))
    scan_post(doc.body, "the review")
    path = f"repos/{doc.repo}/pulls/{doc.pr}"
    check_head(api, path, doc.head_sha)
    event, state = (
        ("APPROVE", "APPROVED")
        if doc.verdict == "GO"
        else ("REQUEST_CHANGES", "CHANGES_REQUESTED")
    )
    existing = find_existing(
        api, doc.repo, doc.pr, doc.head_sha, doc.run, author, state=state
    )
    if existing is not None:
        return "exists", existing
    trailer = attribution(identity_value)
    body = f"{render(doc)}\n{trailer}\n"
    return "posted", send_review(
        api, ReviewSubmission(path, doc.head_sha, body, event, doc.metadata)
    )


def dismiss(
    api: ReviewAPI,
    repo: str,
    pr: int,
    review_id: int,
    reason: str,
) -> None:
    """Edit a marked review to prefix its body with `SUPERSEDED: <reason>`.

    Require a plain-text reason of at most 200 characters with no markers.
    Preserve the original marker. Lint only the added line: the old body was
    linted when posted and ends with a trailer that Vale would refuse.
    """
    one_line = reason.splitlines() == [reason]
    if not one_line or len(reason) > _REASON_LIMIT or _MARKER_SYNTAX.search(reason):
        message = "reason must be one line of at most 200 characters without markers"
        raise ReviewError(message)
    scan_post(reason, "the dismissal reason")
    path = f"repos/{repo}/pulls/{pr}/reviews/{review_id}"
    response = api.request("GET", path)
    match cast("dict[str, object] | None", response):  # pragma: no mutate -- cast
        case {
            "body": str(body),
            "state": (
                "COMMENTED" | "APPROVED" | "CHANGES_REQUESTED" | "DISMISSED"
            ) as state,
        }:
            if parse_marker(body) is not None:
                if not _dismissed(state, body):
                    superseded = f"SUPERSEDED: {reason}"
                    if problems := lint_post(superseded):
                        raise ReviewError("\n".join(problems))
                    api.request("PUT", path, {"body": f"{superseded}\n{body}"})
                return
        case _:  # pragma: no mutate -- falls through to the same refusal
            pass
    message = "expected a submitted review marked for this pull request"
    raise ReviewError(message)


def reply(
    api: ReviewAPI,
    repo: str,
    pr: int,
    review_id: int,
    text: str,
) -> int:
    """Post a PR issue comment and return its ID.

    Use the review's head to format `Re review <id> (head <sha8>): <text>`
    followed by a separate `<!-- tbhb-reply v1 review=<id> -->` marker line.

    """
    if _MARKER_SYNTAX.search(text):
        message = "reply text must not contain markers"
        raise ReviewError(message)
    scan_post(text, "the reply")
    review = api.request("GET", f"repos/{repo}/pulls/{pr}/reviews/{review_id}")
    match cast("dict[str, object] | None", review):  # pragma: no mutate -- cast
        case {"commit_id": str(head)} if _HEAD.fullmatch(head):
            body = f"Re review {review_id} (head {head[:8]}): {text}\n"
        case _:
            message = "review lacks a 40-hex commit ID"
            raise ReviewError(message)
    if problems := lint_post(body):
        raise ReviewError("\n".join(problems))
    body += f"<!-- tbhb-reply v1 review={review_id} -->"
    response = api.request("POST", f"repos/{repo}/issues/{pr}/comments", {"body": body})
    match cast("dict[str, object] | None", response):  # pragma: no mutate -- cast
        case {"id": int(comment_id)}:
            return comment_id
        case _:
            message = "missing reply comment ID"
            raise ReviewError(message)
