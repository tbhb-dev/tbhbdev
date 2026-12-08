# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words apidiff

from comparison import label

# The headings of the text that apidiff prints, with the word that the design
# report shows for the changes under each.
HEADINGS = {"Incompatible changes:": "breaking", "Compatible changes:": "added"}


def api_changes(text: str) -> list[str]:
    """Render the changes in the text that apidiff prints for one module."""
    kind = ""
    lines: list[str] = []
    for line in text.splitlines():
        if line in HEADINGS:
            kind = HEADINGS[line]
        elif line.startswith("- "):
            name, _, detail = line[2:].partition(": ")
            detail = "" if detail == "added" else f" {detail}"
            lines.append(f"- {kind}: {label(name)}{detail}")
    return lines


def api_section(texts: dict[str, str]) -> str:
    """List the exported API changes of each module path, from its apidiff text."""
    result = ["## Exported API changes", ""]
    for module, text in sorted(texts.items()):
        changes = api_changes(text) or ["No exported API changes."]
        result.extend((f"### {label(module)}", "", *changes, ""))
    return "\n".join(result)
