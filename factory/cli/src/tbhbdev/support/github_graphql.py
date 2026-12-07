# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Send GitHub GraphQL queries over gh or the REST client."""

import json
from typing import TYPE_CHECKING, Protocol, cast, runtime_checkable

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence


class GraphQLError(RuntimeError):
    """A GitHub GraphQL request or response failed."""


@runtime_checkable
class RestTransport(Protocol):
    """REST client capable of posting to the GitHub GraphQL endpoint."""

    def request(
        self, method: str, path: str, payload: dict[str, object] | None = None
    ) -> object: ...


class GhResult(Protocol):
    """Completed process attributes read from a gh invocation."""

    @property
    def returncode(self) -> int: ...

    @property
    def stdout(self) -> str: ...

    @property
    def stderr(self) -> str: ...


type GhTransport = Callable[[Sequence[str]], GhResult]
type Transport = RestTransport | GhTransport


def _gh_call(run: GhTransport, query: str, variables: dict[str, object]) -> object:
    argv = ["api", "graphql", "-f", f"query={query}"]
    for key, value in variables.items():
        flag = "-f" if isinstance(value, str) else "-F"
        argv.extend((flag, f"{key}={value}"))
    done = run(argv)
    if done.returncode != 0:
        message = " ".join(done.stderr.split()) or "gh api graphql failed"
        raise GraphQLError(message)
    try:
        return json.loads(done.stdout)
    except ValueError as exc:
        message = "GitHub returned invalid JSON"
        raise GraphQLError(message) from exc


def _error_message(errors: object) -> str:
    if isinstance(errors, list):
        parts = [
            str(cast("dict[str, object]", item).get("message", item))
            if isinstance(item, dict)
            else str(item)
            for item in cast("list[object]", errors)
        ]
        return "; ".join(parts)
    return str(errors)


def graphql(transport: Transport, query: str, **variables: object) -> dict[str, object]:
    """Send a GraphQL query with variables and return its data object."""
    if isinstance(transport, RestTransport):
        response = transport.request(
            "POST", "graphql", {"query": query, "variables": variables}
        )
    else:
        response = _gh_call(transport, query, variables)
    if not isinstance(response, dict):
        message = "GitHub returned no GraphQL data"
        raise GraphQLError(message)
    typed = cast("dict[str, object]", response)
    if errors := typed.get("errors"):
        raise GraphQLError(_error_message(errors))
    data = typed.get("data")
    if not isinstance(data, dict):
        message = "GitHub returned no GraphQL data"
        raise GraphQLError(message)
    return cast("dict[str, object]", data)
