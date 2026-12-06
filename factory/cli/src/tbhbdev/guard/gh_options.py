# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Options shared by the GitHub command guards."""

import re

VALUE_FLAGS = {"-R", "--repo", "--hostname"}

API_VALUE_FLAGS = {
    "-X", "--method", "-f", "--raw-field", "-F", "--field", "-H", "--header",
    "--input", "-q", "--jq", "-t", "--template", "--cache", "-p", "--preview",
    "--hostname",
}  # fmt: skip

API_FIELD_FLAGS = {"-f", "--raw-field", "-F", "--field"}

ISSUE_READS = {"list", "view", "status"}

WRITE_METHODS = {"POST", "PATCH", "PUT", "DELETE"}

# REST routes that change an issue, a comment or a Project.
ISSUE_ENDPOINT = re.compile(
    r"(?:https?://[^/]+/)?/?(?:repos/[^/]+/[^/]+/issues(?:/.*)?"
    r"|(?:orgs|users)/[^/]+/projectsV2(?:/.*)?)"
)

# A GraphQL mutation on an issue, a comment or a Project; review mutations
# on pull requests are not matched.
ISSUE_MUTATION = re.compile(
    r"\bmutation\b.*?\b((?:add|create|update|delete|close|reopen|transfer|pin"
    r"|unpin|lock|unlock|convert|mark|remove|clear|copy|link|unlink|archive"
    r"|unarchive|minimize|unminimize)(?!PullRequest)\w*(?:Issue|Comment|Project)"
    r"\w*)\s*\(",
    re.DOTALL,
)


def after_global_options(words: list[str]) -> list[str]:
    """Return the subcommand and arguments following gh's global options."""
    i = 0
    while i < len(words) and words[i].startswith("-"):
        i += 2 if words[i] in VALUE_FLAGS else 1
    return words[i:]
