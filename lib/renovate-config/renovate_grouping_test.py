# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Resolve representative updates through the presets' packageRules."""

# cspell:ignore bazelbuild

import re
import unittest
from fnmatch import fnmatchcase
from pathlib import Path

from renovate_test_helpers import parse_preset

ROOT = Path(__file__).parent
DAILY = ["* 5-7 * * *"]
RULES = "https://github.com/tbhb-dev/rules"
CONFIG = "https://github.com/tbhb-dev/tbhbdev"


def rules(*presets):
    found = []
    for preset in presets:
        found += parse_preset((ROOT / preset).read_text()).get("packageRules", [])
    return found


def matches(rule, update):
    """Apply the match keys these presets use; any other key fails the match."""
    for key, wanted in rule.items():
        if not key.startswith("match"):
            continue
        field = {
            "matchManagers": "manager",
            "matchUpdateTypes": "updateType",
            "matchPackageNames": "packageName",
            "matchDepNames": "depName",
            "matchDatasources": "datasource",
            "matchFileNames": "fileName",
        }.get(key)
        if field is None or field not in update:
            return False
        if not any(fnmatchcase(update[field], pattern) for pattern in wanted):
            return False
    return True


def resolve(presets, update):
    """Merge every matching rule in order, so the last one wins."""
    resolved = {}
    for rule in rules(*presets):
        if matches(rule, update):
            resolved.update(rule)
    return resolved


DEFAULT = ["default.json5"]
BAZEL = DEFAULT + ["bazel.json5"]
WORKER = BAZEL + ["cloudflare-worker.json5"]
RULES_CLOUDFLARE = BAZEL + ["rules-cloudflare.json5"]


class GroupingTest(unittest.TestCase):
    def check(self, presets, update, group, schedule=DAILY):
        resolved = resolve(presets, update)
        self.assertEqual(resolved.get("groupName"), group, update)
        if schedule is not None:
            self.assertEqual(resolved.get("schedule"), schedule, update)
        return resolved

    def test_pins_group(self):
        for update_type in ["minor", "patch", "digest", "pinDigest"]:
            action = {
                "manager": "github-actions",
                "packageName": "actions/checkout",
                "depName": "actions/checkout",
                "datasource": "github-tags",
                "updateType": update_type,
            }
            self.assertEqual(
                self.check(DEFAULT, action, "pins")["rebaseWhen"], "behind-base-branch"
            )
        tool = {
            "manager": "mise",
            "packageName": "vale",
            "depName": "vale",
            "datasource": "github-releases",
            "updateType": "minor",
        }
        self.check(BAZEL, tool, "pins")
        config = {
            "manager": "regex",
            "packageName": CONFIG,
            "depName": "tbhb-dev/tbhbdev",
            "datasource": "git-refs",
            "updateType": "digest",
        }
        self.assertIsNone(self.check(BAZEL, config, "pins").get("minimumReleaseAge"))
        for name in ["tbhb_rules", "tbhb_rules_ansible", RULES]:
            rules_pin = {
                "manager": "bazel-module",
                "packageName": name,
                "depName": name,
                "datasource": "git-refs",
                "updateType": "digest",
            }
            self.check(BAZEL, rules_pin, "pins")

    def test_mise_pins_drop_the_v_prefix(self):
        """The launcher's exact-version check rejects a pin written as v1.2.3."""
        for name in ["rumdl", "vale"]:
            update = {
                "manager": "mise",
                "packageName": name,
                "depName": name,
                "datasource": "github-releases",
                "updateType": "minor",
            }
            resolved = resolve(BAZEL, update)
            self.assertEqual(
                resolved.get("extractVersion"), "^v?(?<version>.+)$", update
            )
        action = {
            "manager": "github-actions",
            "packageName": "actions/checkout",
            "depName": "actions/checkout",
            "datasource": "github-tags",
            "updateType": "minor",
        }
        self.assertNotIn("extractVersion", resolve(DEFAULT, action))

    def test_ast_grep_archives(self):
        for platform in [
            "linux_arm64",
            "linux_x86_64",
            "macos_arm64",
            "windows_x86_64",
        ]:
            update = {
                "manager": "bazel",
                "packageName": "ast-grep/ast-grep",
                "depName": f"tbhb_rules_ast_grep_{platform}",
                "datasource": "github-releases",
                "updateType": "patch",
            }
            resolved = self.check(BAZEL, update, "ast-grep", schedule=None)
            self.assertEqual(resolved["rebaseWhen"], "conflicted")

    def test_vale_packages_group_root_bundled_and_bazel_pins(self):
        default = parse_preset((ROOT / "default.json5").read_text())
        manager = next(
            manager
            for manager in default["customManagers"]
            if manager.get("depNameTemplate") == "{{{packageName}}}"
        )
        self.assertEqual(manager["datasourceTemplate"], "github-releases")
        expression = manager["matchStrings"][0].replace("(?<", "(?P<")
        package = "errata-ai/proselint"
        url = f"https://github.com/{package}/releases/download/v0.4.0/proselint.zip"
        self.assertEqual(
            [pin.groupdict() for pin in re.finditer(expression, url)],
            [{"packageName": package, "currentValue": "v0.4.0"}],
        )
        update = {
            "packageName": package,
            "datasource": "github-releases",
            "updateType": "patch",
        }
        group = "{{{packageName}}}"
        for path in [".vale.ini", "factory/cli/src/tbhbdev/support/vale_root/vale.ini"]:
            self.assertTrue(
                any(
                    re.search(pattern[1:-1], path)
                    for pattern in manager["managerFilePatterns"]
                ),
                path,
            )
            self.check(
                BAZEL,
                {**update, "manager": "regex", "fileName": path},
                group,
                schedule=None,
            )
        self.check(BAZEL, {**update, "manager": "bazel"}, group, schedule=None)

    def test_separate_groups(self):
        major = {
            "manager": "github-actions",
            "packageName": "actions/checkout",
            "depName": "actions/checkout",
            "datasource": "github-tags",
            "updateType": "major",
        }
        self.check(DEFAULT, major, "github-actions", schedule=None)
        runner = {
            "manager": "github-actions",
            "packageName": "ubuntu",
            "depName": "ubuntu",
            "datasource": "github-runners",
            "updateType": "minor",
        }
        self.assertEqual(
            self.check(DEFAULT, runner, "{{{depName}}} runner")["rebaseWhen"],
            "conflicted",
        )
        engine = {
            "manager": "github-actions",
            "packageName": "ghcr.io/renovatebot/renovate",
            "depName": "ghcr.io/renovatebot/renovate",
            "datasource": "docker",
            "updateType": "minor",
        }
        self.assertEqual(
            self.check(DEFAULT, engine, "renovate")["rebaseWhen"], "conflicted"
        )
        bazel = {
            "manager": "bazelisk",
            "packageName": "bazelbuild/bazel",
            "depName": "bazel",
            "datasource": "github-releases",
            "updateType": "patch",
        }
        self.assertNotIn("postUpgradeTasks", self.check(BAZEL, bazel, "bazel version"))
        task = self.check(BAZEL + ["bazelrc.json5"], bazel, "bazel version")[
            "postUpgradeTasks"
        ]
        self.assertEqual(task["commands"], ["bazelisk run //:preset.update"])
        worker_rules = {
            "manager": "bazel-module",
            "packageName": "tbhb_rules",
            "depName": "tbhb_rules",
            "datasource": "git-refs",
            "updateType": "digest",
        }
        resolved = self.check(WORKER, worker_rules, "tbhb_rules")
        self.assertIn("postUpgradeTasks", resolved)
        self.assertEqual(resolved["rebaseWhen"], "conflicted")

    def test_rules_cloudflare(self):
        root_config = parse_preset((ROOT.parents[1] / "renovate.json5").read_text())
        self.assertIn(
            "github>tbhb-dev/tbhbdev//lib/renovate-config/rules-cloudflare.json5",
            root_config["extends"],
        )
        workspace = "lib/rules/cloudflare/e2e/smoke"
        commands = [
            "bazelisk run //:worker_types_test.update",
            "bazelisk run //nested:worker_types_test.update",
        ]
        for name in [
            "vitest",
            "@vitest/some-subpackage",
            "@cloudflare/vitest-plugin",
            "wrangler",
            "playwright",
            "playwright-core",
        ]:
            update = {
                "manager": "npm",
                "packageName": name,
                "depName": name,
                "datasource": "npm",
                "updateType": "minor",
            }
            resolved = self.check(RULES_CLOUDFLARE, update, None, schedule=None)
            self.assertIs(resolved.get("automerge"), False, update)
            tasks = resolved["postUpgradeTasks"]
            self.assertEqual(tasks["commands"], commands, update)
            self.assertEqual(tasks["workingDirTemplate"], workspace, update)
            self.assertEqual(tasks["executionMode"], "branch", update)
            self.assertEqual(
                tasks["fileFilters"],
                [
                    f"{workspace}/worker-configuration.d.ts",
                    f"{workspace}/nested/worker-configuration.d.ts",
                ],
                update,
            )
        other = {
            "manager": "npm",
            "packageName": "typescript",
            "depName": "typescript",
            "datasource": "npm",
            "updateType": "minor",
        }
        self.assertNotIn(
            "postUpgradeTasks", self.check(RULES_CLOUDFLARE, other, None, schedule=None)
        )

    def test_security_updates_skip_cooldown(self):
        default = parse_preset((ROOT / "default.json5").read_text())
        self.assertIs(default.get("osvVulnerabilityAlerts"), True)
        alerts = default["vulnerabilityAlerts"]
        self.assertIn("minimumReleaseAge", alerts)
        self.assertIsNone(alerts["minimumReleaseAge"])
        self.assertEqual(alerts["rebaseWhen"], "conflicted")

    def test_later_groups_reset_rebase(self):
        """Rules merge field by field, so a group rule after the pins rules must reset rebaseWhen."""
        for preset in sorted(ROOT.glob("*.json5")):
            for rule in rules(preset.name):
                group = rule.get("groupName")
                if group in (None, "pins") or (
                    preset.name == "default.json5" and group == "github-actions"
                ):
                    continue
                self.assertEqual(
                    rule.get("rebaseWhen"), "conflicted", (preset.name, group)
                )
        for presets, name in [(BAZEL, "bazel"), (BAZEL + ["python.json5"], "uv")]:
            update = {
                "manager": "mise",
                "packageName": name,
                "depName": name,
                "datasource": "github-releases",
                "updateType": "patch",
            }
            if name == "bazel":
                update["packageName"] = "bazelbuild/bazel"
            self.assertEqual(
                resolve(presets, update).get("rebaseWhen"), "conflicted", update
            )

    def test_no_post_upgrade_task_in_pins(self):
        for preset in sorted(ROOT.glob("*.json5")):
            for rule in rules(preset.name):
                if "postUpgradeTasks" in rule:
                    self.assertNotEqual(rule.get("groupName"), "pins", preset.name)

    def test_harness_group(self):
        presets = DEFAULT + ["../../renovate.json5"]
        for update in [
            {
                "manager": "regex",
                "packageName": "openai/codex",
                "depName": "openai/codex",
                "datasource": "github-releases",
                "updateType": "minor",
            },
            {
                "manager": "regex",
                "packageName": "@anthropic-ai/claude-code",
                "depName": "@anthropic-ai/claude-code",
                "datasource": "npm",
                "updateType": "patch",
            },
            {
                "manager": "npm",
                "packageName": "@anthropic-ai/sandbox-runtime",
                "depName": "@anthropic-ai/sandbox-runtime",
                "datasource": "npm",
                "updateType": "minor",
            },
            {
                "manager": "regex",
                "packageName": "astral-sh/python-build-standalone",
                "depName": "astral-sh/python-build-standalone",
                "datasource": "github-releases",
                "updateType": "minor",
            },
            {
                "manager": "regex",
                "packageName": "@agentclientprotocol/codex-acp",
                "depName": "@agentclientprotocol/codex-acp",
                "datasource": "npm",
                "updateType": "minor",
            },
            {
                "manager": "regex",
                "packageName": "@agentclientprotocol/claude-agent-acp",
                "depName": "@agentclientprotocol/claude-agent-acp",
                "datasource": "npm",
                "updateType": "patch",
            },
        ]:
            resolved = self.check(presets, update, "harness", schedule=None)
            self.assertEqual(resolved.get("minimumReleaseAge"), "12 hours", update)
            self.assertIs(resolved.get("automerge"), False, update)
            self.assertEqual(resolved.get("rebaseWhen"), "conflicted", update)

        root_config = parse_preset((ROOT.parents[1] / "renovate.json5").read_text())
        managers = {
            m.get("depNameTemplate"): m for m in root_config.get("customManagers", [])
        }
        for role, pkg in [
            ("codex_acp", "@agentclientprotocol/codex-acp"),
            ("claude_agent_acp", "@agentclientprotocol/claude-agent-acp"),
        ]:
            manager = managers.get(pkg)
            self.assertIsNotNone(manager, pkg)
            self.assertEqual(manager["datasourceTemplate"], "npm")
            self.assertEqual(
                manager["managerFilePatterns"],
                [f"/^ops/ansible/roles/{role}/defaults/main\\.yml$/"],
            )


if __name__ == "__main__":
    unittest.main()
