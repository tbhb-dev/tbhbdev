# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words gometrics rdeps

import json
import sys
import tokenize
from pathlib import Path

import yaml
from comparison import difference, package_table
from coupling import commits, ranking
from metrics import Report, budget_failures, measure, median_test_reach


def read_tree(root: Path) -> dict[str, str]:
    if not root.is_dir():
        raise NotADirectoryError(root)
    package = [root.name] if (root / "__init__.py").is_file() else []
    modules = {}
    for path in sorted(root.rglob("*.py")):
        name = ".".join([*package, *path.relative_to(root).with_suffix("").parts])
        with tokenize.open(path) as file:
            modules[name] = file.read()
    return modules


def go_test_reach(report: Report, rdeps: str) -> None:
    """Count the Go tests that reach each package of a Go report.

    Each line of rdeps is a package name and a go_test label, as printed by
    `bazel query 'kind(go_test, rdeps(//..., LIBRARY))'` for that package.
    """
    tests: dict[str, set[str]] = {}
    for line in rdeps.splitlines():
        package, label = line.split()
        tests.setdefault(package, set()).add(label)
    for name, metrics in report["modules"].items():
        metrics["test_files"] = len(tests.get(name, ()))


def snapshot(root: Path) -> Report:
    # A Go module arrives as the JSON report that factory/cli/cmd/gometrics
    # prints, since go/packages loads it. A file of rdeps lines beside it
    # holds the test reach, which only Bazel can query.
    if root.suffix == ".json":
        report: Report = json.loads(root.read_text(encoding="utf-8"))
        rdeps = root.with_suffix(".rdeps")
        if rdeps.is_file():
            go_test_reach(report, rdeps.read_text(encoding="utf-8"))
        return report
    return measure(read_tree(root / "src"), read_tree(root / "tests"))


def check(budget: Path, root: Path) -> int:
    report = snapshot(root)
    failures = budget_failures(report, json.loads(budget.read_text(encoding="utf-8")))
    sys.stderr.writelines(f"{failure}\n" for failure in failures)
    return bool(failures)


def layer_patterns(root: Path) -> list[tuple[str, str]]:
    architecture = root / ".go-arch-lint.yml"
    if not architecture.is_file():
        return []
    config = yaml.safe_load(architecture.read_text(encoding="utf-8"))
    components: dict[str, dict[str, str | list[str]]] = config["components"]
    layers = []
    for layer, component in sorted(components.items()):
        paths = component["in"]
        layers.extend(
            (pattern, layer)
            for pattern in ([paths] if isinstance(paths, str) else paths)
        )
    return layers


def history(log: Path, root: Path) -> str:
    # The log is `git log --name-only --format=%x00`. Advisory: it never gates.
    changes = commits(log.read_text(encoding="utf-8"))
    complexity = {
        name: (root / name).read_bytes().count(b"\n")
        for name in set().union(*changes)
        if (root / name).is_file()
    }
    return ranking(changes, complexity)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--history"]:
        sys.stdout.write(history(Path(argv[1]), Path(argv[2])))
        return 0
    if argv[:1] == ["--check"]:
        return check(Path(argv[1]), Path(argv[2]))
    # The Go section follows `--go BASE.json HEAD.json`, the output of the
    # factory/cli/cmd/gometrics collector on each side. A missing or broken
    # file raises, so a failed collection never yields a Python-only report.
    argv, go = (
        (argv[: argv.index("--go")], argv[argv.index("--go") + 1 :])
        if "--go" in argv
        else (argv, [])
    )
    base_root, head_root = map(Path, argv)
    base, head = snapshot(base_root), snapshot(head_root)
    for name, report in (("base", base), ("head", head)):
        data = json.dumps(report, indent=2, sort_keys=True)
        Path(f"{name}.json").write_text(data + "\n", encoding="utf-8")
    sys.stdout.write(difference(base, head))
    sys.stdout.write(f"\nMedian test reach: {median_test_reach(head):g}\n")
    if go:
        go_base, go_head = (snapshot(Path(path)) for path in go)
        sys.stdout.write("\n" + difference(go_base, go_head, "Go design report"))
        base_packages = package_table(go_base["modules"], layer_patterns(base_root))
        head_packages = package_table(go_head["modules"], layer_patterns(head_root))
        sys.stdout.write(
            f"\n## Package metrics\n\n### Base\n\n{base_packages}\n"
            f"\n### Head\n\n{head_packages}\n"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
