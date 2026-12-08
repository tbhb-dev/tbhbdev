# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import re

JUSTIFICATION = re.compile(r"^Dependency:\s+`?([^\s`]+)`?\s+[—-]\s+\S", re.MULTILINE)


def module_path(name: str) -> str:
    return name.partition("@")[0]


def dependencies(graph: str) -> tuple[list[str], int]:
    """Read the direct dependencies and the transitive count from `go mod graph`.

    Each line is a module and one of its requirements. The module on the first
    line is the main module.
    """
    edges: dict[str, set[str]] = {}
    for line in graph.splitlines():
        parent, child = line.split()
        edges.setdefault(parent, set()).add(child)
    main = graph.split(maxsplit=1)[0] if graph.strip() else ""
    seen: set[str] = set()
    pending = list(edges.get(main, ()))
    while pending:
        name = pending.pop()
        if name != main and name not in seen:
            seen.add(name)
            pending.extend(edges.get(name, ()))
    direct = sorted({module_path(name) for name in edges.get(main, ())})
    return direct, len(seen)


def unjustified(added: list[str], body: str) -> list[str]:
    """List the added dependencies that the pull request body does not justify."""
    justified = set(JUSTIFICATION.findall(body))
    return [name for name in added if name not in justified]
