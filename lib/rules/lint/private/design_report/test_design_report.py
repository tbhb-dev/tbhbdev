# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words gometrics

import json
import os
import shutil
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, main

from comparison import difference
from metrics import measure, median_test_reach

from design_report import main as run_report
from design_report import read_tree, snapshot

FIXTURES = Path(__file__).with_name("testdata")


def failure(argv: list[str]) -> type[Exception]:
    try:
        run_report(argv)
    except (ValueError, OSError) as error:
        return type(error)
    raise AssertionError(argv)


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

    def test_standard_report_appends_go_section(self) -> None:
        # The shared entry point reads two Python trees and the Go collector
        # output of each side, as preflight and CI call it.
        go = ["--go", str(FIXTURES / "go_base.json"), str(FIXTURES / "go_head.json")]
        python, combined = StringIO(), StringIO()
        with TemporaryDirectory() as tmp:
            (Path(tmp) / "tests").mkdir()
            shutil.copytree(FIXTURES / "src", Path(tmp) / "src")
            argv = [tmp, tmp]
            cwd = Path.cwd()
            os.chdir(tmp)
            try:
                with redirect_stdout(python):
                    assert run_report(argv) == 0
                with redirect_stdout(combined):
                    assert run_report([*argv, *go]) == 0
                # A broken collection must not give a Python-only report.
                assert failure([*argv, "--go", go[1]]) is ValueError
                missing = failure([*argv, "--go", "missing.json", "missing.json"])
                assert missing is FileNotFoundError
            finally:
                os.chdir(cwd)
        report = combined.getvalue()
        assert report.startswith(python.getvalue())
        python_part, go_part = report.split("# Go design report")
        assert "cumulative component dependency | 2 | 2 | +0 |" in python_part
        assert "| cumulative component dependency | 3 | 4 | +1 |" in go_part
        assert "<code>d</code> (new)" in go_part

    def test_go_package_budgets_ratchet_independently(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            old, new = root / "old.json", root / "new.json"
            argv = [tmp, tmp, "--go", str(old), str(new)]
            cwd = Path.cwd()
            os.chdir(tmp)
            try:
                empty: dict[str, tuple[int, int]] = {}
                for base, head, failures in (
                    (empty, {"pkg": (2000, 40)}, ()),
                    (empty, {"pkg": (2001, 40)}, ("2001 code lines (limit 2000)",)),
                    (empty, {"pkg": (2000, 41)}, ("41 exports (limit 40)",)),
                    ({"pkg": (2002, 42)}, {"pkg": (2002, 42)}, ()),
                    ({"pkg": (2002, 42)}, {"pkg": (2001, 41)}, ()),
                    (
                        {"pkg": (2001, 41)},
                        {"pkg": (2001, 42)},
                        ("42 exports (limit 41)",),
                    ),
                    (
                        {"pkg": (2001, 41)},
                        {"pkg": (2002, 40)},
                        ("2002 code lines (limit 2001)",),
                    ),
                    ({"pkg": (2001, 41)}, empty, ()),
                ):
                    with self.subTest(base=base, head=head):
                        for path, packages in ((old, base), (new, head)):
                            modules = {
                                name: {"lines": lines, "public_names": exports}
                                for name, (lines, exports) in packages.items()
                            }
                            path.write_text(
                                json.dumps({"totals": {}, "modules": modules}),
                                encoding="utf-8",
                            )
                        errors = StringIO()
                        with redirect_stdout(StringIO()), redirect_stderr(errors):
                            assert run_report(argv) == bool(failures)
                        assert errors.getvalue().splitlines() == [
                            f"pkg: {failure}" for failure in failures
                        ]
            finally:
                os.chdir(cwd)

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


if __name__ == "__main__":
    main()
