# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words apidiff gometrics

import json
import os
import shutil
import subprocess  # nosec B404
import sys
import tokenize
from pathlib import Path

from comparison import difference
from metrics import APIChanges, Report, budget_failures, measure, median_test_reach

API_MODULES = ("factory/config", "factory/support")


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


def module_dir(root: Path, module_path: str) -> Path:
    if (root / module_path).is_dir():
        return root / module_path
    if root.name == "cli" and root.parent.name == "factory":
        return root.parent.parent / module_path
    return root / module_path


def collect_api_changes(base_root: Path, head_root: Path) -> dict[str, APIChanges]:
    if not (base_root.is_dir() and head_root.is_dir()):
        return {}
    tool = os.environ.get("DESIGN_REPORT_APIDIFF") or shutil.which("gometrics")
    if not tool:
        return {}
    changes: dict[str, APIChanges] = {}
    for module_path in API_MODULES:
        old = module_dir(base_root, module_path)
        new = module_dir(head_root, module_path)
        if not ((old / "go.mod").is_file() and (new / "go.mod").is_file()):
            continue
        result = subprocess.run(  # noqa: S603  # nosec B603
            [tool, "--apidiff", str(old), str(new)],
            check=True,
            capture_output=True,
            text=True,
        )
        entry: APIChanges = json.loads(result.stdout)
        if entry.get("compatible") or entry.get("incompatible"):
            changes[module_path] = entry
    return changes


def main(argv: list[str]) -> int:
    if argv[:1] == ["--check"]:
        return check(Path(argv[1]), Path(argv[2]))
    base_path, head_path = Path(argv[0]), Path(argv[1])
    base, head = snapshot(base_path), snapshot(head_path)
    if api_changes := collect_api_changes(base_path, head_path):
        head["api_changes"] = api_changes
    for name, report in (("base", base), ("head", head)):
        data = json.dumps(report, indent=2, sort_keys=True)
        Path(f"{name}.json").write_text(data + "\n", encoding="utf-8")
    sys.stdout.write(difference(base, head))
    sys.stdout.write(f"\nMedian test reach: {median_test_reach(head):g}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
