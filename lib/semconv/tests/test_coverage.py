# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check each model trigger and each current signal maps to one fault type."""

import collections
import re
import unittest
from pathlib import Path

from tbhb_semconv import faults

_FIXTURES = Path(__file__).parent / "fixtures"
_GAP_HEADING = "### Fault types from current signals"
_TYPE = re.compile(r"^\| `([a-z_.]+)` \|")


def _signal_types() -> list[str]:
    """Return the fault type of each row in the current-signals table."""
    text = (_FIXTURES / "fault-table.md").read_text()
    table = text.split(_GAP_HEADING, 1)[1]
    rows = (_TYPE.match(line) for line in table.splitlines())
    return [row.group(1) for row in rows if row and row.group(1) != "tbhb.fault.type"]


class CoverageTest(unittest.TestCase):
    def test_each_fixture_trigger_id_maps_to_exactly_one_fault_type(self):
        ids = (_FIXTURES / "pr-loop-triggers.txt").read_text().split()
        mapped = collections.Counter(trigger for trigger, _ in faults.TRIGGERS)
        self.assertEqual(len(ids), 90)
        self.assertEqual(sorted(mapped), sorted(ids))
        self.assertEqual(set(mapped.values()), {1})
        types = [fault for _, fault in faults.TRIGGERS]
        self.assertEqual(len(set(types)), len(types))
        self.assertLessEqual(set(types), set(faults.FAULT_TYPES))

    def test_each_current_signal_maps_to_exactly_one_fault_type(self):
        signal_types = _signal_types()
        self.assertEqual(len(signal_types), 18)
        self.assertEqual(len(set(signal_types)), 18)
        self.assertEqual(sorted(signal_types), sorted(faults.MODEL_GAPS))
        self.assertLessEqual(set(signal_types), set(faults.FAULT_TYPES))

    def test_every_fault_type_has_a_trigger_or_a_signal(self):
        triggered = {fault for _, fault in faults.TRIGGERS}
        self.assertEqual(triggered | set(faults.MODEL_GAPS), set(faults.FAULT_TYPES))
        self.assertFalse(triggered & set(faults.MODEL_GAPS))


if __name__ == "__main__":
    unittest.main()
