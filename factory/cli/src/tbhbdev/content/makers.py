# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Which providers wrote a change, from its Generated-by trailers."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable, Mapping, Sequence

PROVIDERS = frozenset({"anthropic", "openai", "gcp.gemini"})


def generated(
    values: Iterable[str], pairs: Callable[[str], Iterable[tuple[str, str]]]
) -> list[tuple[bool, dict[str, str]]]:
    """Read each Generated-by value, flagged when a tool wrote it.

    A tool value is a ``tbhbdev`` value with a ``command``; it names no harness.
    """
    found = [(value, dict(pairs(value))) for value in values]
    return [
        (value.startswith("tbhbdev") and "command" in attrs, attrs)
        for value, attrs in found
    ]


def provider(model: str) -> str | None:
    """The provider named by a canonical provider:model value."""
    name, _, rest = model.partition(":")
    name = name.casefold()
    return name if name in PROVIDERS and rest else None


def builder_providers(
    commits: Mapping[str, Sequence[tuple[bool, dict[str, str]]]],
) -> tuple[set[str], str | None]:
    """The providers that wrote the commits, or why they can't all be told.

    ``commits`` maps each commit ID to what `generated` returned for it.
    """
    builders: set[str] = set()
    for sha, trailers in sorted(commits.items()):
        if not trailers:
            return builders, f"commit {sha} has no Generated-by trailer"
        named = [provider(a.get("model", "")) for tool, a in trailers if not tool]
        if not named or None in named:
            return builders, (
                f"commit {sha} has no known provider in its Generated-by trailer"
            )
        builders.update(name for name in named if name)
    return builders, None
