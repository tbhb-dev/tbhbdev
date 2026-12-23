# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Decode GitHub pull request and review evidence for the current head."""

import json
from dataclasses import dataclass
from typing import cast

from tbhbdev.merge.review_gate import HEAD_SHA, Check, Review
lazy from tbhbdev.support.json import JSON

PASSING_STATES = frozenset({"CLEAN", "HAS_HOOKS"})
FAILED_CONCLUSIONS = (
    "FAILURE",
    "CANCELLED",
    "TIMED_OUT",
    "ACTION_REQUIRED",
    "STARTUP_FAILURE",
)
FAILED_STATES = ("FAILURE", "ERROR")
PENDING_STATES = ("PENDING", "EXPECTED")
# What gh reports instead of CLEAN while a check is still running.
WAITING_MERGE_STATES = frozenset({"BLOCKED", "UNSTABLE"})
# gh pr view returns up to 100 commits without page data, but every check.
VIEW_LIMIT = 100
RENOVATE = "renovate"


@dataclass(frozen=True)
class PullRequest:
    """What gh reports about the pull request."""

    title: str
    body: str
    head: str
    state: str
    draft: bool
    mergeable: str
    merge_state: str
    renovate: bool = False
    url: object = None
    agent: bool = False
    base: str = ""
    decision: object = None
    rollup: object = None
    commits: object = None


class EvidenceError(ValueError):
    """GitHub did not return usable evidence for the merge decision."""


def refusals(
    request: PullRequest, *, bypass: bool = False, allow_pending: bool = False
) -> list[str]:
    """Why this PR may not merge now, in gh's own words.

    A bypass skips the queue that waits for checks, so it names the pending
    ones and refuses them unless it allows them.
    """
    reasons: list[str] = []
    states = PASSING_STATES
    waiting = pending_checks(request.rollup) if bypass else []
    if waiting and allow_pending:
        states |= WAITING_MERGE_STATES
    elif waiting:
        names = ", ".join(waiting)
        reasons.append(f"pending checks (--allow-pending merges anyway): {names}")
    if request.state != "OPEN":
        reasons.append(f"the PR is {request.state.lower()}")
    if request.draft:
        reasons.append("the PR is a draft")
    if request.mergeable == "UNKNOWN":
        reasons.append("GitHub is still computing mergeability (mergeable=UNKNOWN)")
    elif request.mergeable != "MERGEABLE":
        reasons.append(f"gh reports mergeable={request.mergeable}")
    if request.merge_state not in states:
        reasons.append(f"gh reports mergeStateStatus={request.merge_state}")
    if reasons and (failed := failing_checks(request.rollup)):
        reasons.append("failing checks: " + ", ".join(failed))
    return reasons


def failed_name(entry: object) -> str | None:
    """The name of a failed statusCheckRollup entry, or None."""
    fields = cast("JSON", entry) if isinstance(entry, dict) else {}
    if (
        fields.get("conclusion") in FAILED_CONCLUSIONS
        or fields.get("state") in FAILED_STATES
    ):
        return str(fields.get("name") or fields.get("context"))
    return None


def failing_checks(rollup: object) -> list[str]:
    """Names of the failed entries in gh's statusCheckRollup."""
    entries = cast("list[object]", rollup) if isinstance(rollup, list) else []
    return [name for entry in entries if (name := failed_name(entry))]


def pending_name(entry: object) -> str | None:
    """The name of a statusCheckRollup entry that is still pending, or None."""
    fields = cast("JSON", entry) if isinstance(entry, dict) else {}
    if (
        fields.get("status", "COMPLETED") != "COMPLETED"
        or fields.get("state") in PENDING_STATES
    ):
        return str(fields.get("name") or fields.get("context"))
    return None


def pending_checks(rollup: object) -> list[str]:
    """Names of the pending entries in gh's statusCheckRollup."""
    entries = cast("list[object]", rollup) if isinstance(rollup, list) else []
    return [name for entry in entries if (name := pending_name(entry))]


def view_entries(value: object) -> list[object]:
    """Read gh pr view's commits only when they are known to be complete."""
    if not isinstance(value, list) or len(value) >= VIEW_LIMIT:
        message = "gh pr view returned no usable commits or truncated them"
        raise EvidenceError(message)
    return cast("list[object]", value)


def rollup_entries(value: object, total: int) -> list[object]:
    """Read gh's statusCheckRollup only when it holds all `total` entries."""
    if not isinstance(value, list) or len(value) != total:
        message = "gh pr view returned no usable statusCheckRollup or cut it off"
        raise EvidenceError(message)
    return cast("list[object]", value)


def newest_checks(entries: list[object]) -> list[object]:
    """The newest run of each check name, in the order the names first appear.

    A push cancels the earlier run of a head, so only the latest ``startedAt``
    of a name speaks for it; entries with no name stay as they are.
    """
    newest: dict[object, object] = {}
    for index, entry in enumerate(entries):
        fields = cast("JSON", entry) if isinstance(entry, dict) else {}
        name = fields.get("name") or fields.get("context") or ("", index)
        before = cast("JSON", newest.get(name)) if name in newest else None
        if before is None or str(fields.get("startedAt", "")) >= str(
            before.get("startedAt", "")
        ):
            newest[name] = entry
    return list(newest.values())


def check_entry(entry: object) -> Check:
    match cast("JSON", entry):
        case {
            "name": str(name),
            "status": str(status),
            "conclusion": (str() | None) as conclusion,
        } if name and status:
            return {
                "name": name,
                "status": status.lower(),
                "conclusion": conclusion.lower() if conclusion else None,
            }
        case {"context": str(name), "state": str(state)} if name and state:
            return {"name": name, "status": "completed", "conclusion": state.lower()}
        case _:
            message = "gh pr view returned an invalid statusCheckRollup entry"
            raise EvidenceError(message)


def commit_messages(entries: list[object], head: str) -> list[str]:
    if not entries:
        message = "gh pr view returned no commits for the current head"
        raise EvidenceError(message)
    messages: list[str] = []
    oid = ""
    for entry in entries:
        match cast("JSON", entry):
            case {
                "oid": str(oid),
                "messageHeadline": str(title),
                "messageBody": str(body),
                "authors": list(authors),
            } if HEAD_SHA.fullmatch(oid) and all(
                isinstance((object_fields(row) or {}).get("email"), str)
                for row in cast("list[object]", authors)
            ):
                messages.append(f"{title}\n\n{body}")
            case _:
                message = (
                    "gh pr view returned a commit with invalid SHA, message or authors"
                )
                raise EvidenceError(message)
    if oid != head:
        message = "gh pr view commits do not end at the current head"
        raise EvidenceError(message)
    return messages


def app_reviews(rows: list[object]) -> list[Review]:
    reviews: list[Review] = []
    for row in rows:
        fields = object_fields(row) or {}
        state = fields.get("state")
        if state in ("COMMENTED", "DISMISSED", "PENDING"):
            continue
        author = object_fields(fields.get("author")) or {}
        commit = object_fields(fields.get("commit")) or {}
        login, kind, oid = (
            author.get("login"),
            author.get("__typename"),
            commit.get("oid"),
        )
        key, body = fields.get("id"), fields.get("body")
        if (
            not isinstance(state, str)
            or state not in ("APPROVED", "CHANGES_REQUESTED")
            or not isinstance(login, str)
            or not isinstance(kind, str)
            or not isinstance(oid, str)
            or not HEAD_SHA.fullmatch(oid)
            or not isinstance(key, str)
            or not isinstance(body, str)
        ):
            message = "GitHub returned a review with invalid verdict, author or commit"
            raise EvidenceError(message)
        if kind == "Bot":
            reviews.append(
                {
                    "id": key,
                    "state": state,
                    "body": body,
                    "commit_id": oid,
                    "login": login,
                }
            )
    return reviews


def rollup_total(connection: JSON) -> int:
    """How many checks GitHub counts in the rollup of the PR's last commit."""
    nodes = (object_fields(connection.get("commits")) or {}).get("nodes")
    last = (
        cast("list[object]", nodes)[-1] if isinstance(nodes, list) and nodes else None
    )
    commit = object_fields((object_fields(last) or {}).get("commit")) or {}
    rollup = object_fields(commit.get("statusCheckRollup")) or {}
    total = (object_fields(rollup.get("contexts")) or {}).get("totalCount")
    if not isinstance(total, int):
        message = "gh review lookup returned no usable check count"
        raise EvidenceError(message)
    return total


def review_snapshot(data: JSON, head: str) -> tuple[list[Review], int]:
    """Decode the complete review list and the check count for the expected head."""
    connection: JSON = data
    for key in ("repository", "pullRequest"):
        connection = object_fields(connection.get(key)) or {}
    if not connection:
        message = "gh review lookup returned no usable pull request review data"
        raise EvidenceError(message)
    if connection.get("headRefOid") != head:
        message = "the PR head changed or is missing in the review data"
        raise EvidenceError(message)
    if connection.get("reviewDecision") != "APPROVED":
        message = "GitHub no longer reports reviewDecision=APPROVED"
        raise EvidenceError(message)
    page = object_fields(connection.get("reviews")) or {}
    info = object_fields(page.get("pageInfo")) or {}
    rows = page.get("nodes")
    if info.get("hasNextPage") is not False or not isinstance(rows, list):
        message = "gh review lookup returned a missing or incomplete review list"
        raise EvidenceError(message)
    return app_reviews(cast("list[object]", rows)), rollup_total(connection)


def approval_reasons(request: PullRequest, expected: str | None) -> list[str]:
    """Require a valid head, any caller-supplied match, and GitHub's approval."""
    head = request.head
    if expected is not None and expected != head:
        return [f"expected head {expected}, but the current head is {head}"]
    if not HEAD_SHA.fullmatch(head):
        return ["gh pr view returned no full headRefOid"]
    if not isinstance(request.decision, str) or not request.decision:
        return ["gh pr view returned no reviewDecision"]
    if request.decision != "APPROVED":
        return [f"gh reports reviewDecision={request.decision}"]
    return []


def object_fields(value: object) -> JSON | None:
    """Return the fields of a JSON object, if present."""
    return cast("JSON", value) if isinstance(value, dict) else None


def parse_pull_request(output: str, agent_email: str) -> PullRequest:
    """Read the fields of a pull request view response."""
    try:
        raw: object = json.loads(output)
    except ValueError as exc:
        error = f"gh pr view returned something that is not JSON: {exc}"
        raise SystemExit(error) from exc
    data = object_fields(raw)
    if data is None:
        error = "gh pr view returned no usable pull request"
        raise SystemExit(error)
    who = object_fields(data.get("author")) or {}
    base = data.get("baseRefName")
    commits = cast("list[dict[str, list[dict[str, str]]]]", data.get("commits", []))
    try:
        agent = any(
            author["email"] == agent_email
            for commit in commits
            for author in commit["authors"]
        )
    except KeyError, TypeError:
        error = "gh pr view returned invalid commit authors"
        raise SystemExit(error) from None
    return PullRequest(
        agent=agent,
        renovate=who.get("is_bot") is True and RENOVATE in str(who.get("login")),
        title=str(data.get("title", "")),
        body=str(data.get("body") or ""),
        head=str(data.get("headRefOid", "")),
        base=base if isinstance(base, str) else "",
        state=str(data.get("state", "")),
        draft=data.get("isDraft") is True,
        mergeable=str(data.get("mergeable", "")),
        merge_state=str(data.get("mergeStateStatus", "")),
        url=data.get("url"),
        decision=data.get("reviewDecision"),
        rollup=data.get("statusCheckRollup"),
        commits=data.get("commits"),
    )
