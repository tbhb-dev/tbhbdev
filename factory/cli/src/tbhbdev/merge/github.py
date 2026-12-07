# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read the pull request, its repository rules and its merge queue from GitHub."""

import json
from typing import TYPE_CHECKING, cast
from urllib.parse import quote

from tbhbdev.identity.commit.policy import AGENT_EMAIL
from tbhbdev.identity.models import SLUGS
from tbhbdev.identity.records import HASH_RE
from tbhbdev.identity.trailers import ATTR_PAIR, llm_trailers
from tbhbdev.merge.evidence import (
    EvidenceError,
    PullRequest,
    approval_reasons,
    check_entry,
    commit_messages,
    parse_pull_request,
    refusals,
    review_snapshot,
    view_entries,
)
from tbhbdev.merge.queue import parse_queue_state
from tbhbdev.merge.review_gate import Attribution, Pull, Review, evaluate
from tbhbdev.merge.rules import (
    MERGE_FIELD,
    parse_branch_rules,
    require_merge_commits,
    required_checks,
)
from tbhbdev.pull_request.metadata import NAME_WITH_OWNER, target_of_pr
from tbhbdev.pull_request.tools import GH, find_tool, run
from tbhbdev.support.github_graphql import GraphQLError, graphql

if TYPE_CHECKING:
    import subprocess
    from collections.abc import Sequence

VIEW_FIELDS = (
    "title,body,headRefOid,baseRefName,state,isDraft,mergeable,"
    "mergeStateStatus,statusCheckRollup,author,url,commits,reviewDecision"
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
    argv = [find_tool(GH), "pr", "view", str(number), "--json", VIEW_FIELDS]
    done = run(argv)
    if done.returncode != 0:
        error = f"gh pr view failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    return parse_pull_request(done.stdout, AGENT_EMAIL)


def _gh(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    return run([find_tool(GH), *argv])


def fetch_reviews(target: str, number: int, head: str) -> list[Review]:
    """Read review authors with their GitHub account type."""
    if not NAME_WITH_OWNER.fullmatch(target):
        error = "not merging: can't tell which repository the PR is in"
        raise SystemExit(error)
    owner, repo = target.split("/", 1)
    try:
        data = graphql(_gh, REVIEWS_QUERY, owner=owner, repo=repo, number=number)
    except GraphQLError as exc:
        if isinstance(exc.__cause__, ValueError):
            error = "gh review lookup returned invalid JSON"
            raise SystemExit(error) from None
        if str(exc) == "GitHub returned no GraphQL data":
            message = "gh review lookup returned no usable pull request review data"
            raise EvidenceError(message) from None
        error = f"gh review lookup failed: {exc}"
        raise SystemExit(error) from exc
    return review_snapshot(json.dumps({"data": data}), head)


def own_commits(target: str, base: str, head: str) -> frozenset[str]:
    """Read the SHAs of the commits the head holds and the base branch does not."""
    endpoint = f"repos/{target}/compare/{quote(base, safe='')}...{head}"
    done = run([find_tool(GH), "api", "--paginate", endpoint, "--jq", ".commits[].sha"])
    if done.returncode != 0:
        error = f"gh commit ancestry lookup failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    return frozenset(done.stdout.split())


def verify_head(
    number: int, expected: str | None
) -> tuple[PullRequest, str, list[object]]:
    request = fetch(number)
    prefix = f"not merging PR #{number}: "
    if reasons := refusals(request) or approval_reasons(request, expected):
        error = prefix + "; ".join(reasons)
        raise SystemExit(error)
    target = target_of_pr(request.url)
    try:
        checks = [
            check_entry(entry)
            for entry in view_entries(request.rollup, "statusCheckRollup")
        ]
        entries = view_entries(request.commits, "commits")
        messages = commit_messages(entries, request.head)
        shas = [cast("dict[str, str]", entry)["oid"] for entry in entries]
        reviews = fetch_reviews(target, number, request.head)
        own = own_commits(target, request.base, request.head)
        commits = dict(zip(shas, messages, strict=True))
        pull = Pull(request.head, reviews, checks, commits, own)
        if reasons := evaluate(REVIEWS_APP, pull, ATTRIBUTION):
            error = prefix + "; ".join(reasons)
            raise SystemExit(error)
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
    done = run([find_tool(GH), "repo", "view", target, "--json", MERGE_FIELD])
    if done.returncode != 0:
        error = f"gh repo view failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    require_merge_commits(done.stdout, target)


def branch_rules(target: str, base: str) -> list[object]:
    """Read every page of active rules for the base branch."""
    if not base:
        error = "not merging: gh pr view returned no base branch"
        raise SystemExit(error)
    endpoint = f"repos/{target}/rules/branches/{quote(base, safe='')}"
    done = run([find_tool(GH), "api", "--paginate", "--slurp", endpoint])
    if done.returncode != 0:
        error = f"gh branch rules lookup failed: {' '.join(done.stderr.split())}"
        raise SystemExit(error)
    return parse_branch_rules(done.stdout)


def queue_state(target: str, number: int) -> dict[str, object]:
    """Read the PR's queue status."""
    owner, repo = target.split("/", 1)
    try:
        data = graphql(_gh, QUEUE_QUERY, owner=owner, repo=repo, number=number)
    except GraphQLError as exc:
        error = f"gh merge queue lookup failed: {exc}"
        raise SystemExit(error) from exc
    return parse_queue_state(json.dumps({"data": data}))
