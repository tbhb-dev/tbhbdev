# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import re

from comparison import label

CONTAINER = re.compile(r'^\s*\w+\s*=\s*container\s+"([^"]+)"', re.MULTILINE)
USE_BLOCK = re.compile(r"^use\s*\(([^)]*)\)", re.MULTILINE)
USE_LINE = re.compile(r"^use\s+([^\s(]\S*)", re.MULTILINE)
COMPONENTS = re.compile(r"^components:\n((?:[ ]+\S.*\n?)+)", re.MULTILINE)
COMPONENT = re.compile(r"^ +(\w+):\s*\{in:", re.MULTILINE)
ROW = re.compile(r"^\|\s*`([^`]+)`\s*\|", re.MULTILINE)


def modules(work: str) -> set[str]:
    """List the module directories that a go.work file uses."""
    names = [word for block in USE_BLOCK.findall(work) for word in block.split()]
    names.extend(USE_LINE.findall(work))
    return {name.removeprefix("./") for name in names}


def components(config: str) -> set[str]:
    """List the component names of a go-arch-lint file."""
    return {
        name for body in COMPONENTS.findall(config) for name in COMPONENT.findall(body)
    }


def blocks(view: str) -> set[str]:
    """List the components in the table of the building block view."""
    section = view.partition("## Components")[2].partition("\n## ")[0]
    return set(ROW.findall(section))


def entries(documented: set[str], actual: set[str], place: str) -> list[str]:
    return [
        *(
            f"- missing from the {place}: {label(n)}"
            for n in sorted(actual - documented)
        ),
        *(f"- stale in the {place}: {label(n)}" for n in sorted(documented - actual)),
    ]


def drift_section(
    work: str, workspace: str, config: str, view: str, scope: set[str]
) -> str:
    """List where the Structurizr workspace and the building block view differ.

    The workspace containers are compared with the module directories of
    go.work that are in the scope, the module roots of the tool, and the
    components of go-arch-lint with the building block view.
    """
    lines = [
        *entries(set(CONTAINER.findall(workspace)), modules(work) & scope, "workspace"),
        *entries(blocks(view), components(config), "building block view"),
    ]
    return "\n".join(
        ["## Documentation drift", "", *(lines or ["No documentation drift."]), ""]
    )
