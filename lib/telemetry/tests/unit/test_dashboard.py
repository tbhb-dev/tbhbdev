# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the Grafana dashboard against the launch trace contract."""

import json
import re
import unittest
from pathlib import Path

_NAME_PATTERN = re.compile(r'\{ name =~ "([^"]+)" \}')


class DashboardTest(unittest.TestCase):
    def test_launch_queries_use_tempo(self):
        path = Path(__file__).parents[2] / "dashboards/agents-live.json"
        dashboard = json.loads(path.read_text())
        targets = [
            target for panel in dashboard["panels"] for target in panel["targets"]
        ]
        self.assertTrue(targets)
        for target in targets:
            self.assertEqual(target["datasource"]["uid"], "tempo")
            match = _NAME_PATTERN.search(target["query"])
            if match is None:
                self.fail(f"missing span name selector in query: {target['query']!r}")
            pattern = f"^(?:{match.group(1)})$"
            self.assertRegex("tbhbdev alpha agent launch", pattern)
            self.assertRegex("tbhbdev alpha agent exec", pattern)

    def test_launch_queries_cover_every_dimension(self):
        path = Path(__file__).parents[2] / "dashboards/agents-live.json"
        dashboard = json.loads(path.read_text())
        queries = "\n".join(
            target["query"]
            for panel in dashboard["panels"]
            for target in panel["targets"]
        )
        for key in ("host", "harness", "model", "profile", "outcome"):
            self.assertIn(f"by (span.tbhb.agent.{key})", queries)
        self.assertIn("duration", queries)


if __name__ == "__main__":
    unittest.main()
