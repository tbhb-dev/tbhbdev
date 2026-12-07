# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words gometrics hotspot hotspots pkgb

import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from comparison import difference
from history import analyze_history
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

    def test_history_coupling_and_hotspots(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            subprocess.run(["git", "init", "-q"], cwd=root, check=True)

            def commit(msg: str, files: dict[str, str]) -> None:
                for rel, content in files.items():
                    path = root / rel
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(content, encoding="utf-8")
                subprocess.run(["git", "add", "-A"], cwd=root, check=True)
                subprocess.run(
                    [
                        "git",
                        "-c",
                        "user.name=test",
                        "-c",
                        "user.email=test@example.invalid",
                        "commit",
                        "-qm",
                        msg,
                    ],
                    cwd=root,
                    check=True,
                )

            beta_code = (
                "def complex_fn(x, y):\n"
                "    if x > 0 and y > 0:\n"
                "        for i in range(x):\n"
                "            if i % 2 == 0 or y > 5:\n"
                "                return i\n"
                "    return 0\n"
            )
            gamma_go = (
                "package pkgb\n\n"
                "func run(x int) int {\n"
                "    if x > 0 {\n"
                "        for i := 0; i < x; i++ {\n"
                "            return i\n"
                "        }\n"
                "    }\n"
                "    return 0\n"
                "}\n"
            )
            commit(
                "init",
                {
                    "pkg_a/alpha.py": "def a():\n    return 1\n",
                    "pkg_a/beta.py": beta_code,
                    "pkg_b/gamma.go": gamma_go,
                },
            )
            commit(
                "pair beta and gamma",
                {
                    "pkg_a/beta.py": beta_code + "# v2\n",
                    "pkg_b/gamma.go": gamma_go + "// v2\n",
                },
            )
            commit(
                "pair beta and delta",
                {
                    "pkg_a/beta.py": beta_code + "# v3\n",
                    "pkg_b/delta.py": "def d():\n    return 1\n",
                },
            )
            commit(
                "update delta",
                {
                    "pkg_b/delta.py": "def d():\n    return 2\n",
                },
            )

            report = analyze_history(root)
            coupling_pairs = [
                (c.file_a, c.file_b, c.co_changes) for c in report["coupling"]
            ]
            assert coupling_pairs[0] == ("pkg_a/beta.py", "pkg_b/gamma.go", 2)
            assert ("pkg_a/alpha.py", "pkg_a/beta.py") not in {
                (c.file_a, c.file_b) for c in report["coupling"]
            }

            hotspot_files = [h.file for h in report["hotspots"]]
            assert hotspot_files[0] == "pkg_a/beta.py"
            assert hotspot_files.index("pkg_b/gamma.go") < hotspot_files.index(
                "pkg_b/delta.py"
            )
            assert hotspot_files[-1] == "pkg_a/alpha.py"
            assert run_report(["--history", str(root)]) == 0


if __name__ == "__main__":
    main()
