# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the Grafana dashboards against the launch trace contract."""

import json
import re
import unittest
from pathlib import Path

_NAME_PATTERN = re.compile(r'\{ name =~ "([^"]+)" \}')
_LOOP_RUNS = "ops/o11y/config/grafana/dashboards/agents/loop-runs.json"
_PENDING = "Shows no data until "
_PRIVATE = re.compile(
    r"\.(?:dev|net|com|lan|local|internal)\b|https?://|(?:Plans|Reports|Issues|Decisions)/"
)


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


class LoopRunsDashboardTest(unittest.TestCase):
    def setUp(self):
        path = Path(__file__).parents[4] / _LOOP_RUNS
        self.text = path.read_text()
        self.dashboard = json.loads(self.text)
        self.panels = self.dashboard["panels"]

    def queries(self, panel):
        return "\n".join(t.get("query") or t["expr"] for t in panel["targets"])

    def test_repo_and_host_are_variables(self):
        names = {v["name"] for v in self.dashboard["templating"]["list"]}
        self.assertLessEqual({"repo", "host", "runId"}, names)
        self.assertIn("${host:pipe}", self.text)
        self.assertIn("${repo}", self.text)
        self.assertIsNone(_PRIVATE.search(self.text))

    def test_panels_have_unique_ids_and_known_datasources(self):
        ids = [panel["id"] for panel in self.panels]
        self.assertEqual(len(ids), len(set(ids)))
        for panel in self.panels:
            self.assertIn(panel["datasource"]["uid"], {"tempo", "mimir"})
            self.assertTrue(panel["description"])

    def test_pending_panels_name_their_issue(self):
        pending = [p for p in self.panels if p["description"].startswith(_PENDING)]
        self.assertGreaterEqual(len(pending), 4)
        for panel in pending:
            self.assertIn("traces_spanmetrics_", self.queries(panel))
            self.assertIn("issue", panel["description"].split(".")[0])

    def test_runs_today_panels_read_launch_spans(self):
        today = [p for p in self.panels if not p["description"].startswith(_PENDING)]
        self.assertGreaterEqual(len(today), 3)
        for panel in today:
            self.assertEqual(panel["datasource"]["uid"], "tempo")
            query = self.queries(panel)
            self.assertTrue(
                "tbhbdev alpha agent (exec|launch)" in query or "$runId" in query,
                query,
            )

    def test_drill_down_follows_the_run_id(self):
        table, *_ = self.panels
        links = json.dumps(table["fieldConfig"]["overrides"])
        self.assertIn("var-runId=${__value.raw}", links)
        why = next(p for p in self.panels if "why" in p["title"].lower())
        query = self.queries(why)
        self.assertIn('span.tbhb.run.id = "$runId"', query)
        for field in (
            "span.tbhb.agent.outcome",
            "span.process.exit.code",
            "span.error.type",
        ):
            self.assertIn(field, query)


if __name__ == "__main__":
    unittest.main()
