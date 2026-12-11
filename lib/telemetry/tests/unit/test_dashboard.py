# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check the Grafana dashboards against the launch trace contract."""

import json
import re
import unittest
from pathlib import Path

_NAME_PATTERN = re.compile(r'\{ name =~ "([^"]+)" \}')
_OPS = Path(__file__).parents[4] / "ops/o11y/config/grafana"
_LOOP_HEALTH = _OPS / "dashboards/agents/loop-health.json"
_PRIVATE = re.compile(r"Plans/|Reports/|Issues/|Decisions/|\.(?:local|lan|ts\.net)\b")
_LOOP_RUNS = "ops/o11y/config/grafana/dashboards/agents/loop-runs.json"
_PENDING = "Shows no data until "
_BAZEL = "Bazel "
_TOOL_AND_TURN_PANELS = frozenset(
    {
        "Tool calls",
        "Claude turn tokens",
        "Claude turn model time",
        "Refusals by rule",
        "Codex turns and tool spans",
    }
)
_RUNS_PRIVATE = re.compile(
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
            self.assertRegex("tbhbdev agent launch", pattern)
            self.assertNotRegex("tbhbdev agent exec", pattern)
            self.assertNotIn("exec", target["query"])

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
        self.assertIsNone(_RUNS_PRIVATE.search(self.text))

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
                "tbhbdev agent (exec|launch)" in query or "$runId" in query,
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


class LoopHealthTest(unittest.TestCase):
    def setUp(self):
        self.dashboard = json.loads(_LOOP_HEALTH.read_text())
        self.panels = self.dashboard["panels"]

    def test_panels_are_runs_today_or_name_their_issue(self):
        self.assertTrue(self.panels)
        for panel in self.panels:
            description = panel["description"]
            self.assertTrue(
                description.startswith("Runs today.")
                or re.search(r"Shows data after tbhbdev/[a-z0-9-]+\.", description),
                f"panel {panel['title']!r} neither runs today nor names its issue",
            )
        self.assertTrue(
            any(p["description"].startswith("Runs today.") for p in self.panels)
        )

    def test_repo_and_host_are_variables_and_no_names_leak(self):
        names = {v["name"] for v in self.dashboard["templating"]["list"]}
        self.assertLessEqual({"repo", "host"}, names)
        self.assertIsNone(_PRIVATE.search(_LOOP_HEALTH.read_text()))
        for panel in self.panels:
            if panel["datasource"]["uid"] == "tempo":
                query = panel["targets"][0]["query"]
                self.assertIn("$repo", query)
                self.assertIn("$host", query)

    def test_alert_rules_cover_heartbeat_and_fatal(self):
        rules = (_OPS / "provisioning/alerting/rules.yaml").read_text()
        for uid in ("loop-heartbeat", "loop-fatal"):
            self.assertRegex(rules, rf"- uid: {uid}\n")
        self.assertIn("name: agent-loop", rules)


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


class RunInsideDashboardTest(unittest.TestCase):
    def setUp(self):
        path = _OPS / "dashboards/agents/run-inside.json"
        self.text = path.read_text()
        self.dashboard = json.loads(self.text)
        self.panels = self.dashboard["panels"]

    def queries(self, panel):
        return "\n".join(t.get("expr") or t["query"] for t in panel["targets"])

    def panel(self, title):
        return next(p for p in self.panels if p["title"] == title)

    def test_picker_lists_run_names_of_the_last_seven_days(self):
        self.assertEqual(self.dashboard["time"]["from"], "now-7d")
        picker = next(
            v for v in self.dashboard["templating"]["list"] if v["name"] == "run"
        )
        self.assertEqual(picker["datasource"]["uid"], "loki")
        self.assertIn("tbhb_run_id", picker["definition"])
        self.assertEqual(picker["refresh"], 2)

    def test_panels_read_run_records_from_loki(self):
        self.assertGreaterEqual(len(self.panels), 6)
        ids = [panel["id"] for panel in self.panels]
        self.assertEqual(len(ids), len(set(ids)))
        for panel in self.panels:
            self.assertTrue(panel["description"])
            if (
                panel["title"].startswith(_BAZEL)
                or panel["title"] in _TOOL_AND_TURN_PANELS
            ):
                continue
            for target in panel["targets"]:
                self.assertEqual(target["datasource"]["uid"], "loki")
            self.assertIn('service_name="tbhbdev-run-host"', self.queries(panel))
            self.assertIn('tbhb_record="end"', self.queries(panel))
        self.assertIsNone(_RUNS_PRIVATE.search(self.text))

    def test_run_panels_follow_the_picker(self):
        phases = self.queries(self.panel("Phase seconds"))
        for phase in ("setup", "model", "publication"):
            self.assertIn(f"unwrap phase_seconds_{phase}", phases)
        ended = self.queries(self.panel("How the run ended"))
        for field in ("exit_code", "end_reason", "published_pr"):
            self.assertIn(field, ended)
        for title in ("Phase seconds", "How the run ended"):
            self.assertIn('run="$run"', self.queries(self.panel(title)))

    def test_fleet_panels_cover_first_push_and_lost_runs(self):
        first_push = self.queries(self.panel("Seconds to first push"))
        self.assertIn('published_branch!=""', first_push)
        self.assertNotIn("$run", first_push)
        lost = self.panel("Lost runs by reason")
        self.assertIn("sum by (end_reason)", self.queries(lost))
        self.assertTrue(lost["description"].startswith("Shows no data until"))
        pushes = self.queries(self.panel("Pushes and PRs"))
        self.assertIn("published_pr", pushes)

    def bazel_panels(self):
        return [p for p in self.panels if p["title"].startswith(_BAZEL)]

    def test_bazel_panels_read_invocation_summaries(self):
        panels = self.bazel_panels()
        self.assertEqual(len(panels), 4)
        for panel in panels:
            query = self.queries(panel)
            self.assertIn('event="bazel_invocation"', query)
            self.assertNotIn("tbhbdev-run-host", query)

    def test_invocation_table_follows_the_picker(self):
        table = self.panel("Bazel invocations")
        self.assertEqual(table["type"], "table")
        self.assertIn('tbhb_run_id="$run"', self.queries(table))
        columns = json.dumps(table["transformations"])
        for field in (
            "patterns",
            "class",
            "analysis_ms",
            "actions_executed",
            "action_cache_hits",
        ):
            self.assertIn(field, columns)

    def test_cache_hits_follow_the_picker(self):
        query = self.queries(self.panel("Bazel cache hits and misses"))
        self.assertIn('tbhb_run_id="$run"', query)
        for field in ("action_cache_hits", "action_cache_misses"):
            self.assertIn(f"unwrap {field}", query)

    def test_fleet_rows_count_per_day_over_the_range(self):
        wide = self.panel("Bazel wide commands per day")
        share = self.panel("Bazel cache hit share")
        for panel in (wide, share):
            query = self.queries(panel)
            self.assertNotIn("$run", query)
            self.assertIn("[1d]", query)
            self.assertEqual(panel["targets"][0]["step"], "1d")
            self.assertEqual(panel["targets"][0]["queryType"], "range")
        self.assertIn('class="wide"', self.queries(wide))
        query = self.queries(share)
        self.assertIn("unwrap action_cache_hits", query)
        self.assertIn("unwrap action_cache_misses", query)

    def test_tool_and_refusal_panels_follow_the_picker(self):
        tools = self.panel("Tool calls")
        self.assertEqual(tools["type"], "table")
        self.assertEqual(tools["datasource"]["uid"], "loki")
        tools_query = self.queries(tools)
        self.assertIn('tbhb_run_id="$run"', tools_query)
        self.assertIn('command_hash!=""', tools_query)
        columns = json.dumps(tools["transformations"])
        for field in ("head", "exit_code", "output_bytes", "command_length", "cut"):
            self.assertIn(field, columns)

        refusals = self.panel("Refusals by rule")
        self.assertEqual(refusals["datasource"]["uid"], "loki")
        refusals_query = self.queries(refusals)
        self.assertIn('tbhb_run_id="$run"', refusals_query)
        self.assertIn('event="refusal"', refusals_query)
        self.assertIn("sum by (rule)", refusals_query)

    def test_turn_panels_cover_claude_and_codex(self):
        tokens = self.panel("Claude turn tokens")
        self.assertEqual(tokens["datasource"]["uid"], "loki")
        tokens_query = self.queries(tokens)
        self.assertIn('service_name="claude-code"', tokens_query)
        self.assertIn('tbhb_run_id="$run"', tokens_query)
        self.assertIn('event_name="api_request"', tokens_query)
        for field in ("input_tokens", "output_tokens", "cache_read_tokens"):
            self.assertIn(f"unwrap {field}", tokens_query)

        model_time = self.panel("Claude turn model time")
        self.assertEqual(model_time["datasource"]["uid"], "loki")
        time_query = self.queries(model_time)
        self.assertIn('service_name="claude-code"', time_query)
        self.assertIn('tbhb_run_id="$run"', time_query)
        self.assertIn("unwrap duration_ms", time_query)

        codex = self.panel("Codex turns and tool spans")
        self.assertEqual(codex["datasource"]["uid"], "tempo")
        codex_query = self.queries(codex)
        self.assertIn('resource.tbhb.run.id = "$run"', codex_query)
        self.assertIn("codex", codex_query)
        self.assertIn("turn|tool", codex_query)


if __name__ == "__main__":
    unittest.main()
