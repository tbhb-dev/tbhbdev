# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words apidiff gometrics hotspots rdeps

import json
import os
import shutil
from contextlib import chdir, redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING
from unittest import TestCase, main  # noqa: TID251

from api import api_section
from comparison import difference
from metrics import measure, median_test_reach

from design_report import main as run_report
from design_report import read_tree, snapshot

if TYPE_CHECKING:
    from metrics import Report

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
                    k: python["modules"][name.removeprefix("fixture/")][k]
                    for k in shared
                }
        total = "cumulative_component_dependency"
        assert go["totals"][total] == python["totals"][total] == 3

    def test_go_test_reach_counts_tests_sharing_a_dependency(self) -> None:
        # The rdeps file is what `bazel query 'kind(go_test, rdeps(//..., LIB))'`
        # prints for each package: two tests, t1 on a and t2 on b, share c.
        modules = snapshot(FIXTURES / "go_base.json")["modules"]
        assert {name: m["test_files"] for name, m in modules.items()} == {
            "fixture/a": 1,
            "fixture/b": 2,
            "fixture/c": 2,
        }

    def test_go_base_and_head_change(self) -> None:
        base = snapshot(FIXTURES / "go_base.json")
        head = snapshot(FIXTURES / "go_head.json")
        report = difference(base, head)
        assert "| cumulative component dependency | 3 | 4 | +1 |" in report
        assert "<code>fixture/d</code> (new) — fan out 0 → 1, functions 0 → 1" in report
        assert (
            "<code>fixture/c</code> — abstractness 1 → 0, distance 0 → 1, fan in 2 → 3"
            in report
        )
        assert "## Longest command import path (depth 2)" in report
        assert (
            "<code>fixture/cmd/app</code> → <code>fixture/internal/bridge</code> → "
            "<code>fixture/internal/domain/deep</code>"
        ) in report
        assert median_test_reach(head) == 0

    def test_go_packages_listed_with_layer_and_distance(self) -> None:
        # The same two packages that the Go test measures in its layers fixture.
        report = snapshot(FIXTURES / "go_layers.json")
        table = difference(report, report).split("## Go packages by layer")[1]
        core = (
            "| <code>fixture/core</code> | <code>domain</code> | 0.00 | 0.50 | 0.50 |"
        )
        app = "| <code>fixture/app</code> | <code>entry</code> | 1.00 | 0.00 | 0.00 |"
        assert core in table
        assert app in table
        empty = measure({}, {})
        assert "Go packages by layer" not in difference(empty, empty)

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
        assert "<code>fixture/d</code> (new)" in go_part
        base_table, head_table = go_part.split("### Head")
        assert "### Base" in base_table
        assert (
            "| <code>fixture/c</code> | <code>domain</code> | 0.00 | 1.00 | 0.00 |"
            in (base_table)
        )
        assert (
            "Instability | Abstractness | Distance from the main sequence |"
            in head_table
        )
        for package, layer, metrics in (
            ("a", "entry", "1.00 | 0.00 | 0.00"),
            ("b", "services", "0.50 | 0.50 | 0.00"),
            ("c", "domain", "0.00 | 0.00 | 1.00"),
            ("d", "entry", "1.00 | 0.00 | 0.00"),
        ):
            assert (
                f"| <code>fixture/{package}</code> | <code>{layer}</code> | {metrics} |"
                in (head_table)
            )

    def test_go_package_budget_ratchets_each_metric(self) -> None:
        cases = (
            (2000, 40, 2000, 40, ""),
            (1999, 39, 2000, 40, ""),
            (2000, 40, 2001, 40, "2001 code lines (ceiling 2000)"),
            (2000, 40, 2000, 41, "41 exports (ceiling 40)"),
            (2100, 45, 2099, 44, ""),
            (2100, 45, 2100, 45, ""),
            (2100, 45, 2101, 44, "2101 code lines (ceiling 2100)"),
            (2100, 45, 2099, 46, "46 exports (ceiling 45)"),
            (0, 0, 2001, 40, "2001 code lines (ceiling 2000)"),
            (2100, 45, 0, 0, ""),
        )
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            base, head = root / "go-base.json", root / "go-head.json"
            none: list[str] = []
            for old_lines, old_names, lines, names, message in cases:
                with self.subTest(case=(old_lines, old_names, lines, names)):
                    for path, loc, exports in (
                        (base, old_lines, old_names),
                        (head, lines, names),
                    ):
                        modules = {
                            "example/pkg": {"lines": loc, "public_names": exports}
                        }
                        totals = {
                            "direct_dependencies": 0,
                            "transitive_dependencies": 0,
                        }
                        data = {
                            "totals": totals,
                            "dependencies": none,
                            "modules": modules if loc else {},
                        }
                        path.write_text(json.dumps(data), encoding="utf-8")
                    errors = StringIO()
                    with (
                        chdir(root),
                        redirect_stdout(StringIO()),
                        redirect_stderr(errors),
                    ):
                        status = run_report([tmp, tmp, "--go", str(base), str(head)])
                    assert status == bool(message)
                    assert errors.getvalue() == (
                        f"example/pkg: {message}\n" if message else ""
                    )

    def test_go_dependencies_are_counted_and_need_a_justification(self) -> None:
        head = snapshot(FIXTURES / "go_head.json")
        assert (head["totals"]["direct_dependencies"], head.get("dependencies")) == (
            3,
            ["a", "b", "d"],
        )
        assert head["totals"]["transitive_dependencies"] == 5
        go = ["--go", str(FIXTURES / "go_base.json"), str(FIXTURES / "go_head.json")]
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            body = root / "body.md"
            outcomes = []
            for text in (
                "Why\n",
                "Dependency: `d` -\n",
                "Dependency: `other` — parses the report format\n",
                "Dependency: `d` — parses the report format\n",
            ):
                body.write_text(text, encoding="utf-8")
                errors = StringIO()
                argv = [tmp, tmp, "--pr-body", str(body), *go]
                with chdir(root), redirect_stdout(StringIO()), redirect_stderr(errors):
                    outcomes.append((run_report(argv), errors.getvalue()))
            missing = "d is a new dependency without a justification line\n"

            assert outcomes == [(1, missing)] * 3 + [(0, "")]
            head = json.loads((FIXTURES / "go_head.json").read_text("utf-8"))
            errors = StringIO()
            for name, totals, message in (
                ("wide", {"direct_dependencies": 21}, "21 direct dependencies"),
                (
                    "deep",
                    {"transitive_dependencies": 151},
                    "151 transitive dependencies",
                ),
                ("zero", {"direct_dependencies": 0}, ""),
            ):
                report = {**head, "totals": {**head["totals"], **totals}}
                path = root / f"{name}.json"
                path.write_text(json.dumps(report), encoding="utf-8")
                errors = StringIO()
                argv = [tmp, tmp, "--go", go[1], str(path)]
                with chdir(root), redirect_stdout(StringIO()), redirect_stderr(errors):
                    status = run_report(argv)
                got = errors.getvalue().split(" (")[0]
                assert (status, got) == (int(bool(message)), message)

    def test_go_dependency_allowance_raises_the_ceiling_of_a_listed_module(
        self,
    ) -> None:
        # The fixture head adds `d` to a base of 2 direct and 3 transitive
        # dependencies; the allowance lists `d` at 25 direct and 160 transitive.
        head = json.loads((FIXTURES / "go_head.json").read_text("utf-8"))
        base = str(FIXTURES / "go_base.json")
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            listed = {"direct": 25, "transitive": 160, "reason": "workflow engine"}
            allowances = {
                "listed": {"d": listed},
                "unlisted": {"other": listed},
                "no reason": {"d": {**listed, "reason": " "}},
                "none": None,
            }
            outcomes = []
            for name, totals in (
                ("at", {"direct_dependencies": 27, "transitive_dependencies": 163}),
                ("over direct", {"direct_dependencies": 28}),
                ("over transitive", {"transitive_dependencies": 164}),
                ("unlisted", {"direct_dependencies": 21}),
            ):
                path = root / "candidate.json"
                report = {**head, "totals": {**head["totals"], **totals}}
                path.write_text(json.dumps(report), encoding="utf-8")
                for kind, allowance in allowances.items():
                    config = root / "dependency_allowance.json"
                    config.unlink(missing_ok=True)
                    if allowance is not None:
                        config.write_text(json.dumps(allowance), encoding="utf-8")
                    argv = [tmp, tmp, "--go", base]
                    errors = StringIO()
                    with chdir(root), redirect_stdout(StringIO()):
                        try:
                            with redirect_stderr(errors):
                                status = run_report([*argv, str(path)])
                        except ValueError:
                            status = -1
                    outcomes.append((name, kind, status, errors.getvalue()[:3]))

            assert outcomes == [
                ("at", "listed", 0, ""),
                ("at", "unlisted", 1, "27 "),
                ("at", "no reason", -1, ""),
                ("at", "none", 1, "27 "),
                ("over direct", "listed", 1, "28 "),
                ("over direct", "unlisted", 1, "28 "),
                ("over direct", "no reason", -1, ""),
                ("over direct", "none", 1, "28 "),
                ("over transitive", "listed", 1, "164"),
                ("over transitive", "unlisted", 1, "164"),
                ("over transitive", "no reason", -1, ""),
                ("over transitive", "none", 1, "164"),
                ("unlisted", "listed", 0, ""),
                ("unlisted", "unlisted", 1, "21 "),
                ("unlisted", "no reason", -1, ""),
                ("unlisted", "none", 1, "21 "),
            ]

    def test_go_dependency_allowance_covers_growth_of_an_existing_module(self) -> None:
        base_modules = ["cedar", "old", "other", "shared"]
        base_report: Report = {
            "totals": {"direct_dependencies": 20, "transitive_dependencies": 448},
            "dependencies": ["cedar", "other", "shared"],
            "graph": {
                "modules": base_modules,
                "dependencies": {"cedar": ["old"]},
            },
            "modules": {},
        }
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            (root / "dependency_allowance.json").write_text(
                json.dumps(
                    {
                        "cedar": {"direct": 1, "transitive": 2, "reason": "policy"},
                        "shared": {"direct": 1, "transitive": 1, "reason": "storage"},
                    }
                ),
                encoding="utf-8",
            )
            base, head = root / "go-base.json", root / "go-head.json"
            base.write_text(json.dumps(base_report), encoding="utf-8")
            cases: tuple[tuple[list[str], list[str], list[str], str], ...] = (
                (["json"], [], [], ""),
                (["json", "codec"], [], [], ""),
                (
                    ["json", "codec", "types"],
                    [],
                    [],
                    "451 transitive dependencies (ceiling 450)",
                ),
                (
                    ["json"],
                    ["json"],
                    ["codec"],
                    "450 transitive dependencies (ceiling 449)",
                ),
                (["other"], [], ["json"], "449 transitive dependencies (ceiling 448)"),
                (["json", "codec", "types"], ["codec"], [], ""),
            )
            for cedar, shared, other, message in cases:
                with self.subTest(cedar=cedar, shared=shared, other=other):
                    added = set(cedar + shared + other).difference(base_modules)
                    report: Report = {
                        **base_report,
                        "totals": {
                            **base_report["totals"],
                            "transitive_dependencies": 448 + len(added),
                        },
                        "graph": {
                            "modules": [*base_modules, *sorted(added)],
                            "dependencies": {
                                "cedar": ["old", *cedar],
                                "other": other,
                                "shared": shared,
                            },
                        },
                    }
                    head.write_text(json.dumps(report), encoding="utf-8")
                    errors = StringIO()
                    with (
                        chdir(root),
                        redirect_stdout(StringIO()),
                        redirect_stderr(errors),
                    ):
                        status = run_report([tmp, tmp, "--go", str(base), str(head)])
                    assert status == bool(message)
                    assert errors.getvalue().strip() == message

    def test_go_major_version_bump_needs_no_justification(self) -> None:
        template = json.loads((FIXTURES / "go_head.json").read_text("utf-8"))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            body = root / "body.md"
            body.write_text("Why\n", encoding="utf-8")
            outcomes = []
            for base, head in (
                (["x/go-github/v90"], ["x/go-github/v93"]),
                (["x/go-github"], ["x/go-github/v2"]),
                (["x/go-github/v90"], ["x/go-github/v93", "x/other"]),
                (["x/go-github/v90"], ["x/other/v93"]),
            ):
                paths = []
                for name, names in (("old", base), ("new", head)):
                    path = root / f"{name}.json"
                    path.write_text(
                        json.dumps({**template, "dependencies": names}),
                        encoding="utf-8",
                    )
                    paths.append(str(path))
                errors = StringIO()
                argv = [tmp, tmp, "--pr-body", str(body), "--go", *paths]
                with chdir(root), redirect_stdout(StringIO()), redirect_stderr(errors):
                    outcomes.append((run_report(argv), errors.getvalue()))
            unjustified = "{} is a new dependency without a justification line\n"
            assert outcomes == [
                (0, ""),
                (0, ""),
                (1, unjustified.format("x/other")),
                (1, unjustified.format("x/other/v93")),
            ]

    def test_go_report_without_dependency_data_is_an_error(self) -> None:
        head = json.loads((FIXTURES / "go_head.json").read_text("utf-8"))
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "src").mkdir()
            (root / "tests").mkdir()
            old = root / "old.json"
            totals = {"cumulative_component_dependency": 4}
            old.write_text(json.dumps({**head, "totals": totals}), encoding="utf-8")
            full = str(FIXTURES / "go_head.json")
            messages = []
            for go in ([full, str(old)], [str(old), full]):
                with chdir(root), redirect_stdout(StringIO()):
                    try:
                        run_report([tmp, tmp, "--go", *go])
                    except ValueError as error:
                        messages.append(str(error))
            assert [m.split(" has")[0] for m in messages] == [str(old)] * 2
            assert all("no dependency data" in m for m in messages)

    def test_go_interface_check_fails_for_head_violations(self) -> None:
        output, errors = StringIO(), StringIO()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean = FIXTURES.resolve() / "go_head.json"
            broken = root / "broken.json"
            report = snapshot(clean)
            violation = "consumer.Wide has 6 methods (limit 5)"
            broken.write_text(
                json.dumps({**report, "violations": [violation]}),
                encoding="utf-8",
            )
            (root / "src").mkdir()
            (root / "tests").mkdir()
            with chdir(root), redirect_stdout(output), redirect_stderr(errors):
                assert run_report([tmp, tmp, "--go", str(broken), str(clean)]) == 0
                assert run_report([tmp, tmp, "--go", str(clean), str(broken)]) == 1
        assert errors.getvalue() == f"{violation}\n"

    def test_api_changes_tell_addition_from_breaking_change(self) -> None:
        # The text is what apidiff prints for each module: one release of the
        # config module changes a signature, the first one of support adds.
        config = "go.tbhb.dev/tbhbdev/factory/config"
        support = "go.tbhb.dev/tbhbdev/factory/support"
        texts = {
            config: (FIXTURES / "api_config.txt").read_text(encoding="utf-8"),
            support: (FIXTURES / "api_support.txt").read_text(encoding="utf-8"),
            "go.tbhb.dev/tbhbdev/factory/none": "",
        }
        section = api_section(texts)
        parts = section.split("### ")
        assert parts[0] == "## Exported API changes\n\n"
        old = "func(string) (*Config, error)"
        new = "func(string, int) (*Config, error)"
        by_module = {part.split("\n")[0]: part for part in parts[1:]}
        assert by_module[f"<code>{config}</code>"].rstrip().splitlines()[2:] == [
            f"- breaking: <code>Load</code> changed from {old} to {new}",
            "- added: <code>Config.Name</code>",
        ]
        assert by_module[f"<code>{support}</code>"].rstrip().splitlines()[2:] == [
            "- added: <code>Helper</code>"
        ]
        none = by_module["<code>go.tbhb.dev/tbhbdev/factory/none</code>"]
        assert "No exported API changes." in none
        out = StringIO()
        with redirect_stdout(out):
            assert run_report(["--api", f"{config}={FIXTURES / 'api_config.txt'}"]) == 0
        assert "- breaking: <code>Load</code>" in out.getvalue()
        assert failure(["--api", "no-equals-sign"]) is ValueError

    def test_drift_lists_missing_and_stale_entries_on_both_sides(self) -> None:
        files = {
            "go.work": "use (\n\t./factory/cli\n\t./factory/x\n\t./tools/lint\n)\n",
            "workspace.dsl": (
                'cli = container "factory/cli" "The tool." "Go" {\n'
                '    main = component "main" "Entry." "cmd/app"\n}\n'
                'old = container "factory/old" "Gone." "Go"\n'
            ),
            "arch.yml": (
                "components:\n  cli: {in: internal/cli}\n  repo: {in: internal/repo}\n"
                "\ndeps:\n  cli: {mayDependOn: [cli]}\n"
            ),
            "blocks.md": (
                "## Components\n\n| Component | Kind | Package | Role |\n"
                "| --- | --- | --- | --- |\n"
                "| `cli` | Wiring | `internal/cli` | Parses |\n"
                "| `gone` | Adapter | `internal/gone` | Removed. |\n\n"
                "## Other\n\n| `config` | `load` |\n"
            ),
        }
        out = StringIO()
        with TemporaryDirectory() as tmp, redirect_stdout(out):
            for name, text in files.items():
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            argv = ["--drift", *(str(Path(tmp) / name) for name in files)]
            assert failure(argv) is ValueError
            assert run_report([*argv, "factory/cli", "factory/x"]) == 0
        lines = out.getvalue().splitlines()
        assert lines[0] == "## Documentation drift"
        assert [line for line in lines if line.startswith("- ")] == [
            "- missing from the workspace: <code>factory/x</code>",
            "- stale in the workspace: <code>factory/old</code>",
            "- missing from the building block view: <code>repo</code>",
            "- stale in the building block view: <code>gone</code>",
        ]
        with TemporaryDirectory() as tmp, redirect_stdout(StringIO()) as clean:
            for name, text in files.items():
                (Path(tmp) / name).write_text(text, encoding="utf-8")
            (Path(tmp) / "go.work").write_text("use ./factory/cli\n", encoding="utf-8")
            (Path(tmp) / "workspace.dsl").write_text(
                'c = container "factory/cli" "x" "Go"\n', encoding="utf-8"
            )
            (Path(tmp) / "arch.yml").write_text("components:\n", encoding="utf-8")
            (Path(tmp) / "blocks.md").write_text("## Components\n", encoding="utf-8")
            argv = ["--drift", *(str(Path(tmp) / n) for n in files)]
            assert run_report([*argv, "factory/cli"]) == 0
        assert "No documentation drift." in clean.getvalue()

    def test_history_ranks_coupling_and_hotspots(self) -> None:
        # Three commits: a and b change together twice, c once with both.
        log = "\0\na.py\nb.py\n\0\na.py\nb.py\nc.py\n\0\na.py\n"
        output = StringIO()
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "log.txt").write_text(log, encoding="utf-8")
            for name, lines in (("a.py", 1), ("b.py", 10), ("c.py", 100)):
                (root / name).write_text("x\n" * lines, encoding="utf-8")
            with redirect_stdout(output):
                assert run_report(["--history", str(root / "log.txt"), tmp]) == 0
        report = output.getvalue()
        coupling, hotspots = report.split("## Hotspots")
        pairs = [line for line in coupling.splitlines() if line.startswith("| `")]
        assert pairs == [
            "| `a.py` | `b.py` | 2 |",
            "| `a.py` | `c.py` | 1 |",
            "| `b.py` | `c.py` | 1 |",
        ]
        rows = [line for line in hotspots.splitlines() if line.startswith("| `")]
        assert rows == [
            "| `c.py` | 1 | 100 | 100 |",
            "| `b.py` | 2 | 10 | 20 |",
            "| `a.py` | 3 | 1 | 3 |",
        ]

    def test_difference(self) -> None:
        base = measure({"pkg.a": "pass"}, {})
        assert "| Any | 0 | 0 | +0 |" in difference(base, base)
        assert "Longest command import path" not in difference(base, base)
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
