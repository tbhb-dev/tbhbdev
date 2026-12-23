# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The review-gate check of a pull request, as a pure function.

A pull request passes at its current head when the reviews App's latest
approving or changes-requesting review there approves it, and the conclusion
check succeeded. A bypass with --allow-pending also passes while it is pending.
An approval from a run that wrote a commit does not count.
"""

import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, TypedDict, cast

from tbhbdev.identity.trailers import KEY_GEN, WRAPPED_VALUE
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
    from re import Pattern

MIN_APPROVALS = 1

HEAD_SHA = re.compile(r"[0-9a-f]{40}")
PROVIDERS = frozenset({"anthropic", "openai", "gcp.gemini"})

# The lines that name the run that wrote or opened a pull request.
AUTHOR_LINE = re.compile(
    rf"^(?:Generated-by|Opened-by):[ \t]*LLM\b({WRAPPED_VALUE})$", re.MULTILINE
)
CHECK_RUN_URL = re.compile(r"/job/(\d+)")


class Review(TypedDict):
    id: int | str
    state: str
    commit_id: str
    body: str
    login: str


class Check(TypedDict):
    name: str
    status: str
    conclusion: str | None


@dataclass(frozen=True)
class Pull:
    """What the check reads of a pull request, at its head."""

    head: str
    reviews: Sequence[Review]
    checks: Sequence[Check]
    commits: Mapping[str, str]  # SHA to message, every commit the PR lists
    own: Collection[str]  # SHAs of the commits main does not hold
    waiting: bool = False  # a bypass allows the checks still pending


@dataclass(frozen=True)
class Attribution:
    """How to read and validate attribution from a commit or review footer."""

    trailers: Callable[[str], list[tuple[str, str]]]
    attr_pattern: Pattern[str]
    harnesses: Collection[str]
    hash_pattern: Pattern[str]

    def generated(self, text: str) -> list[dict[str, str]]:
        """Read the attributes of each Generated-by trailer."""
        return [attrs for _, attrs in self.generated_by_kind(text)]

    def generated_by_kind(self, text: str) -> list[tuple[bool, dict[str, str]]]:
        """Read each Generated-by trailer, flagged when a tool wrote it.

        A tool trailer is a ``tbhbdev`` value with a ``command``; it names no
        harness.
        """
        found = [
            (value, dict(self.attr_pattern.findall(value)))
            for key, value in self.trailers(text)
            if key == KEY_GEN
        ]
        return [
            (value.startswith("tbhbdev") and "command" in attrs, attrs)
            for value, attrs in found
        ]

    def known_harness(self, harness: str) -> bool:
        """Whether the harness name before any version is recognized."""
        return harness.lower().partition(":")[0] in self.harnesses

    def launch(self, attrs: dict[str, str]) -> str | None:
        """The run hash in the attribution, if valid."""
        value = attrs.get("run")
        return value if value and self.hash_pattern.fullmatch(value) else None


def review_attribution(body: str, attribution: Attribution) -> dict[str, str]:
    """Read the approving run's attribution from the trailer."""
    footer = body.rstrip().rpartition("\n")[2]
    trailers = attribution.generated(footer)
    if trailers:
        return trailers[0]
    return {}


def author_launches(pull: Pull, attribution: Attribution) -> tuple[set[str], list[str]]:
    """The launch hashes of the Generated-by trailers and any attribution errors.

    Only the pull request's own commits count: a commit a merge from main brought
    in is not the author's to fix. Ancestry tells them apart, not the title.
    """
    launches: set[str] = set()
    reasons: list[str] = []
    for sha, message in pull.commits.items():
        if sha not in pull.own:
            continue
        for tool, attrs in attribution.generated_by_kind(message):
            if (launch := attribution.launch(attrs)) is not None:
                launches.add(launch)
            harness = attrs.get("harness", "")
            if not tool and not attribution.known_harness(harness):
                name = harness or "(none)"
                reasons.append(f"a Generated-by trailer names unknown harness {name}")
    return launches, reasons


def review_reasons(
    app: str, pull: Pull, launches: set[str], attribution: Attribution
) -> list[str]:
    """The reasons the App's latest review does not approve the current head."""
    reasons: list[str] = []
    same_run: list[str] = []
    approvals = 0
    login = app.casefold()
    decisive = [
        review
        for review in pull.reviews
        if review["login"].casefold() == login and review["commit_id"] == pull.head
    ]
    for review in decisive[-1:]:
        if review["state"] == "CHANGES_REQUESTED":
            reasons.append(f"review {review['id']} requests changes at the head")
        else:
            attrs = review_attribution(review["body"], attribution)
            if not attribution.known_harness(attrs.get("harness", "")):
                reasons.append(
                    f"review {review['id']} names no known harness "
                    "in a Generated-by trailer"
                )
            elif attribution.launch(attrs) in launches:
                same_run.append(
                    f"review {review['id']} came from a run that wrote a commit"
                )
            else:
                approvals += 1
    if approvals < MIN_APPROVALS:
        reasons.extend(same_run)
        reasons.append(f"{approvals} approvals at the head, need {MIN_APPROVALS}")
    return reasons


def _outcome(check: Check) -> str:
    """What a check run is: its conclusion once completed, else its status."""
    if check["status"] == "completed":
        return check["conclusion"] or check["status"]
    return check["status"]


def check_reasons(pull: Pull) -> list[str]:
    """The reasons the conclusion check has not succeeded.

    While the pull request is ``waiting``, a pending or not yet listed
    conclusion check is no reason.
    """
    checks = [check for check in pull.checks if check["name"] == "conclusion"]
    if not checks:
        return [] if pull.waiting else ["no checks to verify"]
    if pull.waiting:
        checks = [check for check in checks if check["status"] == "completed"]
    return [
        f"check {check['name']} is {_outcome(check)}"
        for check in checks
        if not (check["status"] == "completed" and check["conclusion"] == "success")
    ]


def evaluate(app: str, pull: Pull, attribution: Attribution) -> list[str]:
    """The reasons a pull request fails at its head; none means it passes."""
    if not HEAD_SHA.fullmatch(pull.head):
        return [f"the pull request head {pull.head!r} is not a full commit SHA"]
    launches, attribution_reasons = author_launches(pull, attribution)
    reasons = review_reasons(app, pull, launches, attribution)
    reasons.extend(check_reasons(pull))
    reasons.extend(attribution_reasons)
    return reasons


def provider(attrs: Mapping[str, str]) -> str | None:
    """The provider named by a canonical provider:model attribute."""
    name, _, model = attrs.get("model", "").partition(":")
    name = name.casefold()
    return name if name in PROVIDERS and model else None


def builder_providers(
    pull: Pull, attribution: Attribution
) -> tuple[set[str], str | None]:
    """The providers that built the branch, or why they can't all be told."""
    builders: set[str] = set()
    for sha in sorted(pull.own):
        generated = attribution.generated_by_kind(pull.commits.get(sha, ""))
        if not generated:
            return builders, f"commit {sha} has no Generated-by trailer"
        named = [provider(attrs) for tool, attrs in generated if not tool]
        if None in named:
            return builders, (
                f"commit {sha} has no known provider in its Generated-by trailer"
            )
        builders.update(name for name in named if name)
    return builders, None


def provider_refusal(app: str, pull: Pull, attribution: Attribution) -> str | None:
    """Require provider attribution and an independent approval for bypass."""
    builders, why = builder_providers(pull, attribution)
    if why:
        return why
    if not builders:
        return "the branch has no Generated-by trailer naming a provider"
    review = next(
        r
        for r in reversed(pull.reviews)
        if r["login"].casefold() == app.casefold() and r["commit_id"] == pull.head
    )
    reviewer = provider(review_attribution(review["body"], attribution))
    if reviewer is None:
        return (
            f"review {review['id']} has no known provider in its Generated-by trailer"
        )
    if reviewer in builders:
        return f"review {review['id']} came from branch provider {reviewer}"
    return None


def approving_review(
    app: str, head: str, reviews: Sequence[Review], attribution: Attribution
) -> tuple[str, str | None]:
    """The id and launch hash of the App's latest review at the head."""
    review = next(
        r
        for r in reversed(reviews)
        if r["login"].casefold() == app.casefold() and r["commit_id"] == head
    )
    attrs = review_attribution(review["body"], attribution)
    return str(review["id"]), attribution.launch(attrs)


def check_run_ids(rollup: Iterable[object]) -> list[int]:
    """The check run ids the rollup's detail links name, in order."""
    found = (
        CHECK_RUN_URL.search(str(cast("JSON", entry).get("detailsUrl")))
        for entry in rollup
    )
    return [int(match[1]) for match in found if match]


def caller_refusal(
    texts: Iterable[str], caller: Mapping[str, str], attribution: Attribution
) -> str | None:
    """Why the caller may not merge a pull request its own run wrote or opened.

    ``texts`` are the commit messages and the body. The caller is known by its
    session hash.
    """
    if not (session := caller.get("session")):
        return "can't establish the caller's identity"
    for text in texts:
        for line in AUTHOR_LINE.findall(text):
            if dict(attribution.attr_pattern.findall(line)).get("session") == session:
                return "the caller's own session wrote this PR"
    return None
