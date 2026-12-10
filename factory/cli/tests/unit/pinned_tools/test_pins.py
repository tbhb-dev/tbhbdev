# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify the pull request tool pins and the version output they accept."""

import json
from pathlib import Path
from typing import cast

import pytest

from tbhbdev.pinned_tools import pins as tool_pins

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)


def test_mise_pins_match_the_rules_pins() -> None:
    manifest = Path(__file__).with_name("rules-tool-pins.json")
    if not manifest.exists():
        manifest = WORKSPACE / "lib/rules/pins/tools.json"
    rules = cast("dict[str, dict[str, object]]", json.loads(manifest.read_text()))
    mise = tool_pins.read_pins(WORKSPACE)
    for name, key in (
        ("gitleaks", "gitleaks"),
        ("scc", "aqua:boyter/scc"),
        ("vale", "vale"),
    ):
        assert mise[key] == rules[name]["version"]


@pytest.mark.parametrize(("name", "prefix"), [("cspell", ""), ("rumdl", "rumdl ")])
def test_prose_tool_version_output(name: str, prefix: str) -> None:
    version = "1.2.3"
    assert tool_pins.version_problem(name, version, prefix + version) is None
    assert tool_pins.version_problem(name, version, prefix + "0.0.0") == (
        f"reports 0.0.0, expected pinned version {version}"
    )


def test_check_tool_path_deduplicates_and_prepends_directories() -> None:
    executables = {
        "node": "/mise/node/20/bin/node",
        "npm": "/mise/node/20/bin/npm",
        "cspell": "/mise/cspell/1/bin/cspell",
    }
    assert (
        tool_pins.check_tool_path(executables, "/usr/bin:/bin")
        == "/mise/node/20/bin:/mise/cspell/1/bin:/usr/bin:/bin"
    )
    assert tool_pins.check_tool_path({}, "/usr/bin:/bin") == "/usr/bin:/bin"
