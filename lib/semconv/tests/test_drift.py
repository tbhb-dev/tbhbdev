# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the generated modules match what the generator writes from the YAML."""

import re
import shutil
from pathlib import Path

import generate
import pytest

_OUT = Path(__file__).parents[1] / "python/tbhb_semconv"


def test_generated_files_match_the_yaml():
    rendered = generate.render()
    assert sorted(rendered) == [
        "allowlist.py",
        "attributes.py",
        "enums.py",
        "faults.py",
        "version.py",
    ]
    for name, text in rendered.items():
        assert (_OUT / name).read_text() == text, f"{name} drifted"


def test_no_stray_module_is_stored():
    stored = {p.name for p in _OUT.glob("*.py")} - {"__init__.py"}
    assert stored == set(generate.render())


def test_render_is_deterministic():
    assert generate.render() == generate.render()


def test_schema_version_is_a_12_character_digest():
    assert re.fullmatch(r"[0-9a-f]{12}", generate.schema_version())
    stored = (_OUT / "version.py").read_text()
    match = re.search(r'SCHEMA_VERSION = "([0-9a-f]{12})"', stored)
    assert match is not None
    assert match.group(1) == generate.schema_version()


def test_main_reads_and_writes_the_workspace_tree(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    """`bazel run` starts in runfiles; main must use BUILD_WORKSPACE_DIRECTORY."""
    source = Path(__file__).parents[1]
    package = tmp_path / "lib/semconv"
    shutil.copytree(source / "model", package / "model")
    (package / "python/tbhb_semconv").mkdir(parents=True)
    monkeypatch.setenv("BUILD_WORKSPACE_DIRECTORY", str(tmp_path))
    generate.main()
    for name, text in generate.render().items():
        written = package / "python/tbhb_semconv" / name
        assert written.read_text() == text, name
        assert (_OUT / name).read_text() == text, name
