# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the semconv registry files for parse, naming and the issue's rules."""

import re
import unittest
from pathlib import Path

import yaml

_MODEL = Path(__file__).parents[1] / "model"
_NAME = re.compile(r"tbhb(\.[a-z][a-z0-9_]*)+")
_COMMITTING = {"build", "ci_fix", "merge_main"}
_PRIVATE = (".ts.net", "tbhb-dev/")


def _load(name: str) -> dict:
    return yaml.safe_load((_MODEL / name).read_text())


def _imported() -> list[str]:
    return [
        r["ref"] for r in _load("imports.yaml")["attribute_groups"][0]["attributes"]
    ]


def _live() -> list[dict]:
    paths = (_MODEL / "tbhb/attributes").glob("*.yaml")
    return [a for p in paths for a in yaml.safe_load(p.read_text())["attributes"]]


class RegistryTest(unittest.TestCase):
    def test_every_file_parses_as_definition_2(self):
        docs = [yaml.safe_load(p.read_text()) for p in _MODEL.rglob("*.yaml")]
        self.assertGreaterEqual(len(docs), 6)
        for doc in docs:
            if "dependencies" not in doc:
                self.assertEqual(doc["file_format"], "definition/2")

    def test_names_are_lowercase_dotted_snake_case(self):
        for attr in _live() + _load("deprecated.yaml")["attributes"]:
            name = attr["key"]
            self.assertTrue(_NAME.fullmatch(name), name)

    def test_no_semconv_namespace_is_reused_under_tbhb(self):
        reserved = {name.split(".")[0] for name in _imported()}
        self.assertIn("gen_ai", reserved)
        for attr in _live():
            self.assertNotIn(attr["key"].split(".")[1], reserved, attr["key"])

    def test_attributes_are_closed_or_identifiers_and_say_if_metric(self):
        for attr in _live():
            key = attr["key"]
            self.assertEqual(attr["stability"], "development", key)
            self.assertIsInstance(attr["annotations"]["metrics"], bool, key)
            if attr["type"] == "string":
                self.assertIs(attr["annotations"].get("identifier"), True, key)
            elif isinstance(attr["type"], dict):
                self.assertTrue(attr["type"]["members"], key)
                self.assertNotIn("identifier", attr["annotations"], key)

    def test_roles_set_expects_commit(self):
        role = next(a for a in _live() if a["key"] == "tbhb.run.role")
        expects_commit = {
            member["id"]: member["annotations"]["expects_commit"]
            for member in role["type"]["members"]
        }
        self.assertEqual(expects_commit, {r: r in _COMMITTING for r in expects_commit})
        self.assertEqual(len(expects_commit), 5)

    def test_host_health_keys_are_metric_labels_and_the_target_is_an_identifier(self):
        attrs = {
            a["key"]: a for a in _load("tbhb/attributes/host_health.yaml")["attributes"]
        }
        target = attrs["tbhb.host_health.target"]
        check = attrs["tbhb.host_health.check"]
        self.assertIs(target["annotations"]["identifier"], True)
        self.assertIs(target["annotations"]["metrics"], True)
        self.assertIs(check["annotations"]["metrics"], True)
        values = [m["value"] for m in check["type"]["members"]]
        self.assertEqual(values, ["reachable", "disk", "memory"])

    def test_deprecated_names_replace_every_live_agent_name(self):
        known = {a["key"] for a in _live()} | set(_imported())
        deprecated = _load("deprecated.yaml")["attributes"]
        self.assertEqual(len(deprecated), 17)
        for attr in deprecated:
            self.assertTrue(attr["key"].startswith("tbhb.agent."), attr["key"])
            self.assertIn(attr["deprecated"]["renamed_to"], known)
        self.assertFalse([a for a in _live() if a["key"].startswith("tbhb.agent.")])

    def test_no_private_name_appears(self):
        for path in _MODEL.rglob("*.yaml"):
            for needle in _PRIVATE:
                self.assertNotIn(needle, path.read_text(), str(path))


if __name__ == "__main__":
    unittest.main()
