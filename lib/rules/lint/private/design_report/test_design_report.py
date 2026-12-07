# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words apidiff gometrics

import json
import os
import stat
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from comparison import difference
from metrics import measure, median_test_reach

from design_report import main as run_report
from design_report import read_tree, snapshot

FIXTURES = Path(__file__).with_name("testdata")


class DesignReportTest(TestCase):
    def test_dependency_graph(self) -> None:
        sources = read_tree(FIXTURES / "src")
        report = measure(sources, {"test_a": "import pkg.a", "test_b": "import pkg.b"})
        modules = report["modules"]
        a, b, init = (modules[f"pkg.{name}"] for name in ("a", "b", "__init__"))
        assert (a["fan_out"], a["instability"]) == (2, 1)
        assert (b["fan_in"], b["test_files"]) == (1, 2)
        assert (init["fan_in"], init["test_files"]) == (1, 2)
        assert report["totals"]["cumulative_component_dependency"] == 2
        assert report["totals"]["initializers_with_statements"] == 0

    def test_go_report_matches_python_shared_metrics(self) -> None:
        # factory/cli/cmd/gometrics measures the same three packages and
        # expects these numbers in its Go test.
        python = measure(
            {
                "a": "import b\nimport c\n\n\ndef run():\n    b.g()\n    c.f()\n",
                "b": "import c\n\n\ndef g():\n    c.f()\n",
                "c": "def f():\n    pass\n",
            },
            {},
        )
        go = snapshot(FIXTURES / "go_base.json")
        shared = ("fan_in", "fan_out", "instability", "functions", "public_names")
        for name, metrics in go["modules"].items():
            with self.subTest(name=name):
                assert {k: metrics[k] for k in shared} == {
                    k: python["modules"][name][k] for k in shared
                }
        total = "cumulative_component_dependency"
        assert go["totals"][total] == python["totals"][total] == 3

    def test_go_base_and_head_change(self) -> None:
        base = snapshot(FIXTURES / "go_base.json")
        head = snapshot(FIXTURES / "go_head.json")
        report = difference(base, head)
        assert "| cumulative component dependency | 3 | 4 | +1 |" in report
        assert "<code>d</code> (new) — fan out 0 → 1, functions 0 → 1" in report
        assert "<code>c</code> — fan in 2 → 3" in report
        assert median_test_reach(head) == 0

    def test_difference(self) -> None:
        base = measure({"pkg.a": "pass"}, {})
        assert "| Any | 0 | 0 | +0 |" in difference(base, base)
        head = measure({"pkg.a": "pass\n" * 301, "pkg.__init__": "value = 1"}, {})
        report = difference(base, head)
        assert "| modules over 300 lines | 0 | 1 | +1 |" in report
        assert "| initializers with statements | 0 | 1 | +1 |" in report
        limits = report.split("## New modules over limits")[1]
        assert "pkg.__init__" in limits
        assert "pkg.a" not in limits

    def test_test_reach_budget(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            files = {
                "src/a.py": "import b",
                "src/b.py": "",
                "src/c.py": "",
                "tests/test_a.py": "import a",
                "tests/test_b.py": "import b",
            }
            for name, text in files.items():
                (root / name).parent.mkdir(exist_ok=True)
                (root / name).write_text(text, encoding="utf-8")
            budget = root / "budget.json"
            for ceilings, status in (
                ({"median": 0}, 1),
                ({"median": 1}, 0),
                ({"median": 1, "modules": {"b": 1}}, 1),
                ({"modules": {"b": 2, "a": 1}}, 0),
                ({"modules": {"missing": 1}}, 1),
            ):
                with self.subTest(ceilings=ceilings):
                    budget.write_text(json.dumps(ceilings), encoding="utf-8")
                    assert run_report(["--check", str(budget), str(root)]) == status

    def test_inline_exceptions_by_rule_id(self) -> None:
        base = (
            "a = 1  # noqa: E501\n"
            "b = 2  # noqa: E501\n"
            "c = f()  # type: ignore[attr-defined]\n"
        )
        head = base + (
            "d = 3  # noqa: PLR0913, e501\n"
            "e = 4  # noqa\n"
            "f = g()  # pyrefly: ignore[bad-call]  # noqa: E501\n"
            "h = i()  # type: ignore[attr-defined, misc]\n"
            "j = k()  # pyright: ignore\n"
        )
        before = measure({"sample": base}, {})
        after = measure({"sample": head}, {})
        counts = {
            "noqa E501": (2, 4),
            "noqa PLR0913": (0, 1),
            "noqa bare": (0, 1),
            "type ignore attr-defined": (1, 2),
            "type ignore misc": (0, 1),
            "pyrefly ignore bad-call": (0, 1),
            "pyright ignore bare": (0, 1),
        }
        table = difference(before, after)
        for name, (old, new) in counts.items():
            with self.subTest(name=name):
                assert before["totals"].get(name, 0) == old
                assert after["totals"][name] == new
                assert f"| {name} | {old} | {new} | {new - old:+d} |" in table

    def test_annotations(self) -> None:
        fixture = FIXTURES / "annotations.txt"
        imports = "import typing as t\nfrom collections.abc import Mapping as M\n"
        for line in fixture.read_text(encoding="utf-8").splitlines():
            expected_any, expected_mapping, source = line.split(" ", 2)
            with self.subTest(source=source):
                text = imports + source.replace(r"\n", "\n")
                totals = measure({"sample": text}, {})["totals"]
                assert totals["Any"] == int(expected_any)
                assert totals["dict_str_object_annotations"] == int(expected_mapping)

    def test_api_changes_distinguishes_addition_from_breaking_change(self) -> None:
        base = measure({"pkg.a": "pass"}, {})
        head = measure({"pkg.a": "pass"}, {})
        breaking_msg = "func Load: changed from func(string) error to func(int) error"
        head["api_changes"] = {
            "factory/config": {
                "compatible": ["func Added: added"],
                "incompatible": [breaking_msg],
            },
            "factory/support": {
                "compatible": ["type Helper: added"],
                "incompatible": [],
            },
        }
        report = difference(base, head)
        assert "## Exported API changes" in report
        assert "<code>factory/config</code>" in report
        assert "<code>factory/support</code>" in report
        breaking, _, additions = report.partition("Additions (compatible):")
        assert breaking_msg in breaking
        assert "func Added: added" in additions
        assert "type Helper: added" in additions

    def test_collect_api_changes_uses_both_module_paths(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            for side in ("base", "head"):
                (root / side / "src").mkdir(parents=True)
                (root / side / "tests").mkdir(parents=True)
                for module in ("factory/config", "factory/support"):
                    mod_dir = root / side / module
                    mod_dir.mkdir(parents=True)
                    (mod_dir / "go.mod").write_text(
                        f"module go.tbhb.dev/tbhbdev/{module}\n", encoding="utf-8"
                    )
            calls_log = root / "calls.txt"
            tool = root / "fake_apidiff.py"
            tool.write_text(
                "#!/usr/bin/env python3\n"
                "import json, sys\n"
                "from pathlib import Path\n"
                f"log = Path({str(calls_log)!r})\n"
                "with log.open('a', encoding='utf-8') as f:\n"
                "    f.write(f'{sys.argv[2]}|{sys.argv[3]}\\n')\n"
                "if 'factory/config' in sys.argv[2]:\n"
                "    out = {\n"
                "        'compatible': ['func Added: added'],\n"
                "        'incompatible': ['func Broken: changed'],\n"
                "    }\n"
                "else:\n"
                "    out = {\n"
                "        'compatible': ['func SupportNew: added'],\n"
                "        'incompatible': [],\n"
                "    }\n"
                "print(json.dumps(out))\n",
                encoding="utf-8",
            )
            tool.chmod(tool.stat().st_mode | stat.S_IXUSR)

            old_env = os.environ.get("DESIGN_REPORT_APIDIFF")
            old_cwd = Path.cwd()
            os.environ["DESIGN_REPORT_APIDIFF"] = str(tool)
            os.chdir(root)
            try:
                assert run_report([str(root / "base"), str(root / "head")]) == 0
            finally:
                os.chdir(old_cwd)
                if old_env is None:
                    os.environ.pop("DESIGN_REPORT_APIDIFF", None)
                else:
                    os.environ["DESIGN_REPORT_APIDIFF"] = old_env

            calls = calls_log.read_text(encoding="utf-8").splitlines()
            assert len(calls) == 2
            assert any("factory/config" in c for c in calls)
            assert any("factory/support" in c for c in calls)
            head_data = json.loads((root / "head.json").read_text(encoding="utf-8"))
            assert head_data["api_changes"]["factory/config"]["incompatible"] == [
                "func Broken: changed"
            ]
            assert head_data["api_changes"]["factory/support"]["compatible"] == [
                "func SupportNew: added"
            ]


if __name__ == "__main__":
    main()
