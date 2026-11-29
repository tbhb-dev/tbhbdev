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


_PR_FLOW = Path(__file__).parents[4] / (
    "ops/o11y/config/grafana/dashboards/agents/loop-pr-flow.json"
)
_PENDING_PATTERN = re.compile(r"^No data until the change that .+ lands\.")


class LoopPrFlowDashboardTest(unittest.TestCase):
    def setUp(self):
        self.dashboard = json.loads(_PR_FLOW.read_text())
        self.panels = self.dashboard["panels"]

    def test_panels_read_tempo_or_mimir(self):
        self.assertGreaterEqual(len(self.panels), 4)
        for panel in self.panels:
            self.assertIn(panel["datasource"]["uid"], {"tempo", "mimir"})
            for target in panel["targets"]:
                self.assertEqual(target["datasource"], panel["datasource"])

    def test_pending_panels_name_their_issue(self):
        pending = [
            panel for panel in self.panels if "No data until" in panel["description"]
        ]
        self.assertTrue(pending)
        self.assertLess(len(pending), len(self.panels))
        for panel in pending:
            self.assertRegex(panel["description"], _PENDING_PATTERN)

    def test_repo_and_host_are_variables(self):
        names = {variable["name"] for variable in self.dashboard["templating"]["list"]}
        self.assertTrue({"repo", "host"} <= names)
        queries = "\n".join(
            target["query"] if panel["datasource"]["uid"] == "tempo" else target["expr"]
            for panel in self.panels
            for target in panel["targets"]
        )
        self.assertIn("${repo:pipe}", queries)
        self.assertIn("${host:pipe}", queries)

    def test_no_literal_host_or_repo(self):
        text = _PR_FLOW.read_text()
        self.assertNotRegex(
            text, r'(?:host|repository)[\w.]*\s*=~?\s*\\"(?!\$\{|\.\*)[^\\"]'
        )
        self.assertNotRegex(text, r"tbhb-dev/|\.ts\.net|/home/")


if __name__ == "__main__":
    unittest.main()
