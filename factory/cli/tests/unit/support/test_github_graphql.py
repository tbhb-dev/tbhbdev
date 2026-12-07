# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Tests for the GitHub GraphQL support module."""

import json
import subprocess
from typing import TYPE_CHECKING

import pytest

from tbhbdev.support import github_graphql

if TYPE_CHECKING:
    from collections.abc import Sequence


class FakeRest:
    """Minimal REST transport returning queued responses."""

    def __init__(self, *responses: object) -> None:
        self._responses = list(responses)
        self.calls: list[tuple[str, str, dict[str, object] | None]] = []

    def request(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> object:
        self.calls.append((method, path, payload))
        return self._responses.pop(0)


def fake_gh(
    stdout: str, *, returncode: int = 0, stderr: str = ""
) -> tuple[list[list[str]], github_graphql.GhTransport]:
    """Build a fake gh transport that records argv."""
    calls: list[list[str]] = []

    def run(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
        calls.append(list(argv))
        return subprocess.CompletedProcess(
            list(argv), returncode, stdout=stdout, stderr=stderr
        )

    return calls, run


def test_rest_transport_sends_query_and_returns_data() -> None:
    rest = FakeRest({"data": {"viewer": {"login": "octocat"}}})
    data = github_graphql.graphql(
        rest, "query($n: Int!) { viewer { login } }", n=1, owner="tbhb-dev"
    )
    assert data == {"viewer": {"login": "octocat"}}
    assert rest.calls == [
        (
            "POST",
            "graphql",
            {
                "query": "query($n: Int!) { viewer { login } }",
                "variables": {"n": 1, "owner": "tbhb-dev"},
            },
        )
    ]


def test_gh_transport_sends_query_and_variables() -> None:
    calls, run = fake_gh(json.dumps({"data": {"repository": {"name": "tbhbdev"}}}))
    data = github_graphql.graphql(
        run,
        "query($owner: String!, $number: Int!) { ok }",
        owner="tbhb-dev",
        number=12,
    )
    assert data == {"repository": {"name": "tbhbdev"}}
    assert calls == [
        [
            "api",
            "graphql",
            "-f",
            "query=query($owner: String!, $number: Int!) { ok }",
            "-f",
            "owner=tbhb-dev",
            "-F",
            "number=12",
        ]
    ]


@pytest.mark.parametrize(
    "response",
    [
        {"errors": [{"message": "Resource not accessible"}]},
        {"data": {"viewer": None}, "errors": [{"message": "bad field"}]},
        {"errors": ["plain error"]},
    ],
)
def test_errors_entry_raises_graphql_error_for_rest(response: object) -> None:
    rest = FakeRest(response)
    with pytest.raises(github_graphql.GraphQLError):
        github_graphql.graphql(rest, "query { viewer { login } }")


def test_errors_entry_raises_graphql_error_for_gh() -> None:
    _, run = fake_gh(json.dumps({"errors": [{"message": "not found"}]}))
    with pytest.raises(github_graphql.GraphQLError, match="not found"):
        github_graphql.graphql(run, "query { viewer { login } }")


def test_gh_nonzero_exit_raises_graphql_error() -> None:
    _, run = fake_gh("", returncode=1, stderr="queue\n  unavailable\n")
    with pytest.raises(github_graphql.GraphQLError, match=r"^queue unavailable$"):
        github_graphql.graphql(run, "query { viewer { login } }")


def test_gh_invalid_json_raises_graphql_error() -> None:
    _, run = fake_gh("<html>")
    with pytest.raises(github_graphql.GraphQLError, match="invalid JSON"):
        github_graphql.graphql(run, "query { viewer { login } }")


@pytest.mark.parametrize("response", [{}, {"data": None}, "not-a-dict"])
def test_missing_data_raises_graphql_error(response: object) -> None:
    rest = FakeRest(response)
    with pytest.raises(
        github_graphql.GraphQLError, match="GitHub returned no GraphQL data"
    ):
        github_graphql.graphql(rest, "query { viewer { login } }")
