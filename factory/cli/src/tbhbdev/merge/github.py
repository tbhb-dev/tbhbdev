# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read the pull request, its repository rules and its merge queue from GitHub."""

import json
import time
from typing import TYPE_CHECKING, cast
from urllib.parse import quote

from tbhbdev.identity.commit.policy import AGENT_EMAIL
from tbhbdev.identity.models import SLUGS
from tbhbdev.identity.records import HASH_RE
from tbhbdev.identity.trailers import ATTR_PAIR, llm_trailers
from tbhbdev.merge.evidence import (
    VIEW_LIMIT,
    EvidenceError,
    PullRequest,
    approval_reasons,
    check_entry,
    commit_messages,
    failing_checks,
    newest_checks,
    parse_pull_request,
    refusals,
    review_snapshot,
    rollup_entries,
    view_entries,
)
from tbhbdev.merge.queue import parse_queue_state
from tbhbdev.merge.review_gate import (
    Attribution,
    Pull,
    Review,
    evaluate,
    provider_refusal,
)
from tbhbdev.merge.rules import (
    MERGE_FIELD,
    parse_branch_rules,
    require_merge_commits,
    required_checks,
)
from tbhbdev.pull_request.metadata import NAME_WITH_OWNER, target_of_pr
from tbhbdev.support.github.graphql import GraphQLError, graphql
from tbhbdev.support.tools import gh
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    import subprocess  # nosec B404
    from collections.abc import Sequence

VIEW_FIELDS = (
    "title,body,headRefOid,baseRefName,state,isDraft,mergeable,"
    "mergeStateStatus,statusCheckRollup,author,url,commits,reviewDecision"
)
# The pull request commits endpoint lists at most 250 commits.
COMMITS_LIMIT = 250
COMMITS_JQ = (
    '.[] | (.commit.message | split("\\n")) as $lines | {oid: .sha, '
    "messageHeadline: $lines[0], "
    'messageBody: ($lines[1:] | join("\\n") | ltrimstr("\\n")), '
    "authors: [{email: .commit.author.email}]}"
)
REVIEWS_APP = "tbhb-dev-agent-reviews"
REVIEWS_QUERY = """\
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      headRefOid reviewDecision
      reviews(first: 100) {
        pageInfo { hasNextPage }
        nodes { id state body commit { oid } author { login __typename } }
      }
      commits(last: 1) {
        nodes { commit { statusCheckRollup { contexts(first: 1) { totalCount } } } }
      }
    }
  }
}
"""
QUEUE_QUERY = """\
query($owner: String!, $repo: String!, $number: Int!) {
  repository(owner: $owner, name: $repo) {
    pullRequest(number: $number) {
      state
      isInMergeQueue
      autoMergeRequest { enabledAt }
      mergeCommit { oid }
      timelineItems(last: 1, itemTypes: [REMOVED_FROM_MERGE_QUEUE_EVENT]) {
        nodes { ... on RemovedFromMergeQueueEvent { id reason } }
      }
    }
  }
}
"""


ATTRIBUTION = Attribution(
    llm_trailers,
    ATTR_PAIR,
    frozenset({*SLUGS.values(), "claude", "agy", "gemini"}),
    HASH_RE,
)


def fetch(number: int) -> PullRequest:
    """Read the PR through gh.

    Raises:
        SystemExit: gh fails or does not return JSON.
    """
    done = gh(["pr", "view", str(number), "--json", VIEW_FIELDS])
    if done.returncode != 0:
        error = f"gh pr view failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    return parse_pull_request(done.stdout, AGENT_EMAIL)


def fetch_reviews(target: str, number: int, head: str) -> tuple[list[Review], int]:
    """Read review authors with their account type, and GitHub's check count."""
    if not NAME_WITH_OWNER.fullmatch(target):
        error = "not merging: can't tell which repository the PR is in"
        raise SystemExit(error)
    owner, repo = target.split("/", 1)
    try:
        data = graphql(gh, REVIEWS_QUERY, owner=owner, repo=repo, number=number)
    except GraphQLError as exc:
        if isinstance(exc.__cause__, ValueError):
            error = "gh review lookup returned invalid JSON"
            raise SystemExit(error) from None
        if str(exc) == "GitHub returned no GraphQL data":
            message = "gh review lookup returned no usable pull request review data"
            raise EvidenceError(message) from None
        error = f"gh review lookup failed: {exc}"
        raise SystemExit(error) from exc
    return review_snapshot(data, head)


def own_commits(target: str, base: str, head: str) -> frozenset[str]:
    """Read the SHAs of the commits the head holds and the base branch does not."""
    endpoint = f"repos/{target}/compare/{quote(base, safe='')}...{head}"
    done = gh(["api", "--paginate", endpoint, "--jq", ".commits[].sha"])
    if done.returncode != 0:
        error = f"gh commit ancestry lookup failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    return frozenset(done.stdout.split())


def pull_commits(request: PullRequest, target: str, number: int) -> list[object]:
    """The PR's commits: gh pr view's list, or every commit when gh cut it at 100.

    Raises:
        EvidenceError: The commits endpoint cannot list them all.
        SystemExit: gh fails.
    """
    listed = request.commits
    if not isinstance(listed, list) or len(listed) < VIEW_LIMIT:
        return view_entries(listed)
    endpoint = f"repos/{target}/pulls/{number}/commits"
    done = gh(["api", "--paginate", endpoint, "--jq", COMMITS_JQ])
    if done.returncode != 0:
        error = f"gh commit list lookup failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    entries: list[object] = [json.loads(line) for line in done.stdout.splitlines()]
    if len(entries) >= COMMITS_LIMIT:
        message = (
            f"the PR has at least {len(entries)} commits, and GitHub lists "
            f"at most {COMMITS_LIMIT}"
        )
        raise EvidenceError(message)
    return entries


def verify_head(
    number: int, expected: str | None, *, bypass: bool
) -> tuple[PullRequest, str, list[object]]:
    request = fetch(number)
    for delay in (0.5, 1, 2):
        if request.mergeable != "UNKNOWN":
            break
        time.sleep(delay)
        request = fetch(number)
    prefix = f"not merging PR #{number}: "
    if reasons := refusals(request) or approval_reasons(request, expected):
        error = prefix + "; ".join(reasons)
        raise SystemExit(error)
    target = target_of_pr(request.url)
    try:
        reviews, total = fetch_reviews(target, number, request.head)
        latest = newest_checks(rollup_entries(request.rollup, total))
        checks = [check_entry(entry) for entry in latest]
        entries = pull_commits(request, target, number)
        messages = commit_messages(entries, request.head)
        shas = [cast("dict[str, str]", entry)["oid"] for entry in entries]
        own = own_commits(target, request.base, request.head)
        commits = dict(zip(shas, messages, strict=True))
        pull = Pull(request.head, reviews, checks, commits, own)
        if reasons := evaluate(REVIEWS_APP, pull, ATTRIBUTION):
            error = prefix + "; ".join(reasons)
            raise SystemExit(error)
        if bypass:
            if failed := failing_checks(latest):
                error = prefix + "failing checks: " + ", ".join(failed)
                raise SystemExit(error)
            if why := provider_refusal(REVIEWS_APP, pull, ATTRIBUTION):
                raise SystemExit(prefix + why)
        rules = branch_rules(target, request.base)
        if reasons := required_checks(rules, pull):
            error = prefix + "; ".join(reasons)
            raise SystemExit(error)
    except EvidenceError as exc:
        error = prefix + str(exc)
        raise SystemExit(error) from exc
    return request, target, rules


def check_repository(target: str) -> None:
    """Read the repository's merge setting and require it to be enabled."""
    done = gh(["repo", "view", target, "--json", MERGE_FIELD])
    if done.returncode != 0:
        error = f"gh repo view failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    require_merge_commits(done.stdout, target)


def branch_rules(target: str, base: str, *, host: str = "") -> list[object]:
    """Read every page of active rules for the base branch, on ``host`` if given."""
    if not base:
        error = "not merging: gh pr view returned no base branch"
        raise SystemExit(error)
    endpoint = f"repos/{target}/rules/branches/{quote(base, safe='')}"
    pin = ["--hostname", host] if host else []
    done = gh(["api", *pin, "--paginate", "--slurp", endpoint])
    if done.returncode != 0:
        error = f"gh branch rules lookup failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    return parse_branch_rules(done.stdout)


def queue_state(target: str, number: int, *, host: str = "") -> JSON:
    """Read the PR's queue status, on ``host`` if given."""
    owner, repo = target.split("/", 1)
    pin = ["--hostname", host] if host else []

    def pinned(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        return gh([*argv[:2], *pin, *argv[2:]])

    try:
        data = graphql(pinned, QUEUE_QUERY, owner=owner, repo=repo, number=number)
    except GraphQLError as exc:
        error = f"gh merge queue lookup failed: {exc}"
        raise SystemExit(error) from exc
    return parse_queue_state(json.dumps({"data": data}))
