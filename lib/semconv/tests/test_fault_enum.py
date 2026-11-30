# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the tbhb.fault.type enum against the PR-loop trigger list."""

import re
import unittest
from pathlib import Path

import yaml

_ROOT = Path(__file__).parents[1]
_SEVERITIES = {"info", "warn", "error", "fatal"}
_DETECTORS = {
    "watcher",
    "pr_loop",
    "launcher",
    "run_host",
    "hook",
    "ci",
    "review",
    "github",
    "alert",
}
_RESPONSES = {
    "none",
    "retry",
    "wait",
    "relaunch",
    "triage",
    "escalate_model",
    "escalate_operator",
    "stop",
}
_FORBIDDEN = re.compile(
    r"\bgap\b|\bhost\b|detection|private|\.ts\.net|tbhb-dev/", re.IGNORECASE
)


def _members() -> list[dict]:
    doc = yaml.safe_load((_ROOT / "model/tbhb/attributes/fault.yaml").read_text())
    (fault_type,) = [a for a in doc["attributes"] if a["key"] == "tbhb.fault.type"]
    return fault_type["type"]["members"]


def _trigger_ids() -> list[str]:
    path = _ROOT / "tests/fixtures/pr-loop-triggers.txt"
    return path.read_text().split()


class FaultEnumTest(unittest.TestCase):
    def test_counts_108_members_and_90_trigger_ids(self):
        members = _members()
        ids = _trigger_ids()
        self.assertEqual(len(members), 108)
        self.assertEqual(len(ids), 90)
        self.assertEqual(len(set(ids)), 90)
        self.assertEqual(len({m["value"] for m in members}), 108)

    def test_members_carry_severity_detector_response_and_trigger(self):
        triggers = []
        for member in _members():
            note = member["annotations"]
            self.assertIn(note["severity"], _SEVERITIES, member["value"])
            self.assertTrue(note["detector"], member["value"])
            self.assertLessEqual(set(note["detector"]), _DETECTORS, member["value"])
            self.assertIn(note["response"], _RESPONSES, member["value"])
            if note.get("model_gap"):
                self.assertNotIn("trigger", note, member["value"])
            else:
                triggers.append(note["trigger"])
        self.assertEqual(triggers, _trigger_ids())
        gaps = [m for m in _members() if m["annotations"].get("model_gap")]
        self.assertEqual(len(gaps), 18)

    def test_descriptions_name_no_gap_host_or_private_repo(self):
        for member in _members():
            self.assertTrue(member["brief"], member["value"])
            self.assertIsNone(_FORBIDDEN.search(member["brief"]), member["brief"])


if __name__ == "__main__":
    unittest.main()
