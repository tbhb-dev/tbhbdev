# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Decide which GitHub pull request commands the hook refuses."""

import re
from typing import NamedTuple

from tbhbdev.guard.gh_options import (
    API_FIELD_FLAGS,
    API_VALUE_FLAGS,
    ISSUE_ENDPOINT,
    ISSUE_MUTATION,
    ISSUE_READS,
    WRITE_METHODS,
    after_global_options,
)
from tbhbdev.guard.options import flag_values, split_args
from tbhbdev.guard.payload import Refusal
from tbhbdev.guard.shell_commands import (
    program_of,
    simple_commands,
)

REVIEW_APPROVE_RULE = "gh-pr-review-approve"
API_APPROVE_RULE = "gh-api-approve"
RETIRED_APPROVAL_RULE = "retired-approval-command"
BRANCH_DELETE_RULE = "gh-api-branch-delete"
REVIEW_THREAD_RULE = "gh-api-review-thread"
ISSUE_CLOSE_RULE = "gh-issue-close"
ISSUE_WRITE_RULE = "gh-issue-write"
ISSUE_API_RULE = "gh-api-issue-write"
ISSUE_GRAPHQL_RULE = "gh-graphql-issue-write"
RUN_CANCEL_RULE = "gh-run-cancel"
RUN_RERUN_RULE = "gh-run-rerun"
PR_CLOSE_RULE = "gh-pr-close"
PR_CREATE_RULE = "gh-pr-create"
PR_EDIT_RULE = "gh-pr-edit"
PR_READY_UNDO_RULE = "gh-pr-ready-undo"
PR_READY_RULE = "gh-pr-ready"
PR_MERGE_RULE = "gh-pr-merge"


SUBCOMMANDS = ("create", "edit", "merge", "ready", "close")


GROUPS = {"pr": SUBCOMMANDS, "run": ("rerun", "cancel")}


HINT_LINE = "tbhbdev hint:"


FOOTER = (
    "Use `tbhbdev` for GitHub writes: `tbhbdev --help` lists the "
    "commands, and `tbhbdev session-context` reports this session's context."
)


CHECKED_ISSUE = (
    "From the repository clone, use the checked `tbhbdev issue` command; "
    "`tbhbdev issue --help` lists its verbs."
)


BRANCH_REF = re.compile(r"(?:https?://[^/]+/)?/?repos/[^/]+/[^/]+/git/refs/heads/.+")


PR_NUMBER = re.compile(r"(?:\S*/pull/|#)?(\d+)")


DRAFT = ".github/PULL_REQUEST_DRAFT.md"


TEMPLATE = ".github/PULL_REQUEST_TEMPLATE.md"


GH_RULE = (
    "An agent can't approve a pull request through gh, whoever opened it. "
    "Review runs post the approving review. "
    "Use a COMMENT review to leave feedback directly."
)


REVIEW_VALUE_FLAGS = {"-b", "--body", "-F", "--body-file", "-R", "--repo"}


THREAD_MUTATION = re.compile(
    r"\bmutation\b.*?\b(resolve|unresolve)ReviewThread\s*\(", re.DOTALL
)


APPROVE_FIELD = re.compile(r"\s*event\s*=\s*(?i:approve)\s*")


REVIEWS = re.compile(
    r"(?:https?://[^/]+/)?/?repos/([^/]+)/([^/]+)/pulls/([^/]+)/reviews"
    r"(?:/[^/?#]+/events)?/?(?:\?.*)?"
)


class Match(NamedTuple):
    """A blocked `gh` call: the subcommand, the words after it, and its group."""

    sub: str
    args: list[str]
    group: str = "pr"


def deletes_branch(args: list[str]) -> bool:
    """Whether ``gh api`` args are a DELETE of a ``git/refs/heads/`` ref."""
    methods = flag_values(args, {"-X", "--method"}, API_VALUE_FLAGS)
    endpoints = split_args(args, API_VALUE_FLAGS)[1]
    return bool(
        methods
        and methods[-1].upper() == "DELETE"
        and endpoints
        and BRANCH_REF.fullmatch(endpoints[0])
    )


def gh_match(rest: list[str]) -> Match | None:
    """Match the words after ``gh``: global flags, then a blocked subcommand."""
    words = after_global_options(rest)
    if not words:
        return None
    group, *args = words
    if args and args[0] in GROUPS.get(group, ()):
        return Match(args[0], args[1:], group)
    if group == "issue" and args and args[0] not in ISSUE_READS | {"-h", "--help"}:
        return Match(args[0], args[1:], group)
    return api_match(args) if group == "api" else None


def api_match(args: list[str]) -> Match | None:
    """Match the arguments of ``gh api``: a branch delete or a blocked write."""
    if deletes_branch(args):
        return Match("delete-branch", args, "api")
    if thread := thread_mutation(args):
        return Match(thread, [], "graphql")
    if writes_issue(args):
        return Match("write", args, "issue-api")
    if mutation := issue_mutation(args):
        return Match(mutation, [], "issue-graphql")
    return None


def writes_issue(args: list[str]) -> bool:
    """Whether ``gh api`` args write to an issue, comment or Project route."""
    endpoints = split_args(args, API_VALUE_FLAGS)[1]
    if not endpoints or not ISSUE_ENDPOINT.fullmatch(endpoints[0].split("?")[0]):
        return False
    methods = flag_values(args, {"-X", "--method"}, API_VALUE_FLAGS)
    if methods:
        return methods[-1].upper() in WRITE_METHODS
    # With no method, gh sends a POST once any field or input is given.
    sends = flag_values(args, API_FIELD_FLAGS | {"--input"}, API_VALUE_FLAGS)
    return bool(sends)


def issue_mutation(args: list[str]) -> str | None:
    """The mutation name of an issue, comment or Project mutation, if any."""
    endpoints = split_args(args, API_VALUE_FLAGS)[1]
    if not endpoints or endpoints[0] != "graphql":
        return None
    for value in flag_values(args, API_FIELD_FLAGS, API_VALUE_FLAGS):
        if value.startswith("query=") and (match := ISSUE_MUTATION.search(value)):
            return match[1]
    return None


def thread_mutation(args: list[str]) -> str | None:
    """The review command for a thread mutation in an inline query field."""
    endpoints = split_args(args, API_VALUE_FLAGS)[1]
    if not endpoints or endpoints[0] != "graphql":
        return None
    for value in flag_values(args, API_FIELD_FLAGS, API_VALUE_FLAGS):
        if value.startswith("query=") and (match := THREAD_MUTATION.search(value)):
            return match[1]
    return None


def find(text: str) -> Match | None:
    """The first direct `gh pr create|edit|merge` call in a shell command."""
    for _, words in simple_commands(text):
        found = gh_match(words[1:]) if program_of(words) == "gh" else None
        if found:
            return found
    return None


def approves(word: str) -> bool:
    """Whether a gh pr review flag word turns on ``--approve``."""
    if word == "--approve" or word.startswith("--approve="):
        return True
    if word.startswith("--"):
        return False
    for char in word[1:]:
        if char == "a":
            return True
        if f"-{char}" in REVIEW_VALUE_FLAGS:
            return False
    return False


def posts_approve(args: list[str]) -> bool:
    """Whether ``gh api`` args send a POST whose fields hold ``event=APPROVE``."""
    fields = flag_values(args, API_FIELD_FLAGS, API_VALUE_FLAGS)
    methods = flag_values(args, {"-X", "--method"}, API_VALUE_FLAGS)
    if methods and methods[-1].upper() != "POST":
        return False
    return any(APPROVE_FIELD.fullmatch(field) for field in fields)


def gh_approval(rest: list[str]) -> Refusal | None:
    """The approval route described by the words after gh, if any, with its rule."""
    rest = after_global_options(rest)
    if rest[:2] == ["pr", "review"]:
        flags, _ = split_args(rest[2:], REVIEW_VALUE_FLAGS)
        if any(approves(word) for word in flags):
            return Refusal(REVIEW_APPROVE_RULE, "`gh pr review --approve`")
    if rest[:1] == ["api"]:
        args = rest[1:]
        endpoints = split_args(args, API_VALUE_FLAGS)[1]
        if endpoints and REVIEWS.fullmatch(endpoints[0]) and posts_approve(args):
            return Refusal(API_APPROVE_RULE, "a `gh api` APPROVE review")
    return None


def approval_message(text: str) -> Refusal | None:
    """The deny message for the first approval route in a shell command."""
    for _, words in simple_commands(text):
        program = program_of(words)
        route = None
        if program == "gh":
            route = gh_approval(words[1:])
        elif program.partition("-") == ("tbhb", "-", "approve"):
            route = Refusal(RETIRED_APPROVAL_RULE, "the retired approval command")
        if route:
            return Refusal(route.rule, f"{GH_RULE} The hook blocks {route}.")
    return None


def api_hint(found: Match, number: str) -> Refusal | None:
    """The block message for a blocked ``gh api`` call; None for other groups."""
    if found.group == "api":
        return Refusal(
            BRANCH_DELETE_RULE,
            "A `gh api` branch delete is blocked. For a closed or merged PR, run "
            f"`tbhbdev pr delete-branch {number}` instead.",
        )
    if found.group == "issue-api":
        return Refusal(
            ISSUE_API_RULE,
            f"A `gh api` issue, comment or Project write is blocked. {CHECKED_ISSUE}",
        )
    if found.group == "issue-graphql":
        return Refusal(
            ISSUE_GRAPHQL_RULE,
            f"A `gh api graphql` `{found.sub}` mutation is blocked. {CHECKED_ISSUE}",
        )
    if found.group == "graphql":
        return Refusal(
            REVIEW_THREAD_RULE,
            "A `gh api graphql` review thread mutation is blocked. From the repository "
            f"clone, run `tbhbdev review {found.sub} <PR> <THREAD>`. Use "
            "`tbhbdev review threads <PR>` to find the thread ID.",
        )
    return None


def other_hint(found: Match, number: str) -> Refusal | None:
    """The block message for a close, rerun or write; None for others."""
    if api := api_hint(found, number):
        return api
    blocked = f"`gh {found.group} {found.sub}` is blocked."
    if found.group == "issue" and found.sub == "close":
        return Refusal(
            ISSUE_CLOSE_RULE,
            f"{blocked} From the repository clone, run `tbhbdev issue close "
            f"{number} --reason completed|not-planned [--comment TEXT]` (no --repo).",
        )
    if found.group == "issue":
        return Refusal(ISSUE_WRITE_RULE, f"{blocked} {CHECKED_ISSUE}")
    if found.group == "run" and found.sub == "cancel":
        return Refusal(
            RUN_CANCEL_RULE,
            f"{blocked} Run `tbhbdev run cancel RUN_ID --reason TEXT` "
            "for allowed workflows in tbhb-dev/afakt or tbhb-dev/tbhbdev.",
        )
    if found.group == "run":
        return Refusal(
            RUN_RERUN_RULE,
            f"{blocked} Run `tbhbdev pr rerun N`, where N is the pull request "
            "number, to rerun the failed jobs of its latest run.",
        )
    if found.sub == "close":
        return Refusal(
            PR_CLOSE_RULE,
            f"{blocked} From the repository clone, run `tbhbdev pr close "
            f"{number} --reason TEXT` (no --repo).",
        )
    return None


def hint(found: Match) -> Refusal:
    """The block message: what was blocked and the command to run instead."""
    number = next((m[1] for w in found.args if (m := PR_NUMBER.fullmatch(w))), "<N>")
    other = other_hint(found, number)
    if other:
        return other
    blocked = f"`gh {found.group} {found.sub}` is blocked."
    if found.sub == "create":
        return Refusal(
            PR_CREATE_RULE,
            f"{blocked} Write {DRAFT} from {TEMPLATE}, check it with "
            "`tbhbdev pr check`, then open the PR with "
            "`tbhbdev pr create`.",
        )
    if found.sub == "edit":
        return Refusal(
            PR_EDIT_RULE,
            f"{blocked} Update {DRAFT}, then run "
            f"`tbhbdev pr edit {DRAFT} --pr {number}`.",
        )
    if found.sub == "ready" and "--undo" in found.args:
        return Refusal(
            PR_READY_UNDO_RULE,
            f"{blocked} `tbhbdev pr ready` has no undo. Ask the operator to "
            "return the PR to draft.",
        )
    if found.sub == "ready":
        return Refusal(
            PR_READY_RULE, f"{blocked} Run `tbhbdev pr ready {number}` instead."
        )
    return Refusal(
        PR_MERGE_RULE,
        f"{blocked} Once the PR is approved, run `tbhbdev merge {number}` "
        "(add `--dry-run` to preview the commit message first).",
    )


def repository_message(text: str, *, in_repository: bool) -> Refusal | None:
    """The reason for a command restricted in a tbhb-dev repository."""
    found = find(text) if in_repository else None
    if not found:
        return None
    refusal = hint(found)
    return Refusal(refusal.rule, f"{HINT_LINE}\n{refusal}\n{FOOTER}")
