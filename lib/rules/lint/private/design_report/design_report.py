# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words gometrics

import json
import sys
import tokenize
from pathlib import Path

from comparison import difference, label
from metrics import Report, budget_failures, measure, median_test_reach

GO_BUDGETS = (("lines", "code lines", 2000), ("public_names", "exports", 40))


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


def snapshot(root: Path) -> Report:
    # A Go module arrives as the JSON report that factory/cli/cmd/gometrics
    # prints, since go/packages loads it.
    if root.suffix == ".json":
        report: Report = json.loads(root.read_text(encoding="utf-8"))
        return report
    return measure(read_tree(root / "src"), read_tree(root / "tests"))


def check(budget: Path, root: Path) -> int:
    report = snapshot(root)
    failures = budget_failures(report, json.loads(budget.read_text(encoding="utf-8")))
    sys.stderr.writelines(f"{failure}\n" for failure in failures)
    return bool(failures)


def go_report(base_path: Path, head_path: Path) -> int:
    go_base, go_head = snapshot(base_path), snapshot(head_path)
    sys.stdout.write("\n" + difference(go_base, go_head, "Go design report"))
    failures = []
    for name, metrics in sorted(go_head["modules"].items()):
        previous = go_base["modules"].get(name, {})
        for metric, unit, target in GO_BUDGETS:
            ceiling = max(target, previous.get(metric, 0))
            if (count := metrics[metric]) > ceiling:
                message = f"{count:g} {unit} (ceiling {ceiling:g})"
                failures.append(f"- {label(name)} — {message}\n")
                sys.stderr.write(f"{name}: {message}\n")
    if failures:
        sys.stdout.write("\n## Go packages over budget\n\n")
        sys.stdout.writelines(failures)
        return 1
    return 0


def main(argv: list[str]) -> int:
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
    base, head = (snapshot(Path(path)) for path in argv)
    for name, report in (("base", base), ("head", head)):
        data = json.dumps(report, indent=2, sort_keys=True)
        Path(f"{name}.json").write_text(data + "\n", encoding="utf-8")
    sys.stdout.write(difference(base, head))
    sys.stdout.write(f"\nMedian test reach: {median_test_reach(head):g}\n")
    if go:
        return go_report(Path(go[0]), Path(go[1]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
