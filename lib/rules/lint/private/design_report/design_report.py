# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words apidiff gometrics

import json
import sys
import tokenize
from pathlib import Path

from comparison import APIDiffReport, apidiff_section, difference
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


GO_ARGS = 2


def parse_args(argv: list[str]) -> tuple[list[str], list[str], str | None]:
    positional: list[str] = []
    go: list[str] = []
    apidiff: str | None = None
    index = 0
    while index < len(argv):
        arg = argv[index]
        if arg == "--go":
            go = argv[index + 1 : index + 1 + GO_ARGS]
            if len(go) != GO_ARGS:
                raise ValueError(arg)
            index += 1 + GO_ARGS
        elif arg == "--apidiff":
            if index + 1 >= len(argv):
                raise ValueError(arg)
            apidiff = argv[index + 1]
            index += 2
        else:
            positional.append(arg)
            index += 1
    return positional, go, apidiff


def main(argv: list[str]) -> int:
    if argv[:1] == ["--check"]:
        return check(Path(argv[1]), Path(argv[2]))
    # The Go section follows `--go BASE.json HEAD.json`, the output of the
    # factory/cli/cmd/gometrics collector on each side. A missing or broken
    # file raises, so a failed collection never yields a Python-only report.
    positional, go, apidiff = parse_args(argv)
    base, head = (snapshot(Path(path)) for path in positional)
    for name, report in (("base", base), ("head", head)):
        data = json.dumps(report, indent=2, sort_keys=True)
        Path(f"{name}.json").write_text(data + "\n", encoding="utf-8")
    sys.stdout.write(difference(base, head))
    sys.stdout.write(f"\nMedian test reach: {median_test_reach(head):g}\n")
    if go:
        go_base, go_head = (snapshot(Path(path)) for path in go)
        sys.stdout.write("\n" + difference(go_base, go_head, "Go design report"))
    if apidiff is not None:
        api_report: APIDiffReport = json.loads(
            Path(apidiff).read_text(encoding="utf-8")
        )
        sys.stdout.write("\n" + apidiff_section(api_report))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
