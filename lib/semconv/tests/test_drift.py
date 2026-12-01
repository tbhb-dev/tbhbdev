# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the generated modules match what the generator writes from the YAML."""

import os
import re
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import generate

_OUT = Path(__file__).parents[1] / "python/tbhb_semconv"


class DriftTest(unittest.TestCase):
    def test_generated_files_match_the_yaml(self):
        rendered = generate.render()
        self.assertEqual(
            sorted(rendered),
            ["allowlist.py", "attributes.py", "enums.py", "faults.py", "version.py"],
        )
        for name, text in rendered.items():
            self.assertEqual((_OUT / name).read_text(), text, f"{name} drifted")

    def test_no_stray_module_is_stored(self):
        stored = {p.name for p in _OUT.glob("*.py")} - {"__init__.py", "emit.py"}
        self.assertEqual(stored, set(generate.render()))

    def test_render_is_deterministic(self):
        self.assertEqual(generate.render(), generate.render())

    def test_schema_version_is_a_12_character_digest(self):
        self.assertRegex(generate.schema_version(), r"[0-9a-f]{12}")
        stored = (_OUT / "version.py").read_text()
        match = re.search(r'SCHEMA_VERSION = "([0-9a-f]{12})"', stored)
        self.assertIsNotNone(match)
        self.assertEqual(match.group(1), generate.schema_version())

    def test_main_reads_and_writes_the_workspace_tree(self):
        """`bazel run` starts in runfiles; main must use BUILD_WORKSPACE_DIRECTORY."""
        source = Path(__file__).parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            package = Path(tmp) / "lib/semconv"
            shutil.copytree(source / "model", package / "model")
            (package / "python/tbhb_semconv").mkdir(parents=True)
            with mock.patch.dict(os.environ, {"BUILD_WORKSPACE_DIRECTORY": tmp}):
                generate.main()
            for name, text in generate.render().items():
                written = package / "python/tbhb_semconv" / name
                self.assertEqual(written.read_text(), text, name)
                self.assertEqual((_OUT / name).read_text(), text, name)


if __name__ == "__main__":
    unittest.main()
