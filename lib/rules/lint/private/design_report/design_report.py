# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
# cspell:words apidiff gometrics rdeps

import json
import re
import sys
import tokenize
from pathlib import Path

from api import api_section
from comparison import difference, label
from coupling import commits, ranking
from dependencies import unjustified
from drift import drift_section
from metrics import Report, budget_failures, measure, median_test_reach

Allowance = dict[str, dict[str, int | str]]

GO_BUDGETS = (("lines", "code lines", 2000), ("public_names", "exports", 40))
DEPENDENCY_BUDGETS = (
    ("direct_dependencies", "direct dependencies", 20, "direct"),
    ("transitive_dependencies", "transitive dependencies", 150, "transitive"),
)
MAJOR_VERSION = re.compile(r"/v\d+$")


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


def require_dependencies(report: Report, path: str) -> None:
    # The collector counts dependencies, so a report without them is stale or
    # broken. An explicit zero is data; an absent count is not.
    totals = report["totals"]
    missing = [m for m, _, _, _ in DEPENDENCY_BUDGETS if m not in totals]
    if "dependencies" not in report:
        missing.append("dependencies")
    if missing:
        message = f"{path} has no dependency data: {', '.join(missing)}"
        raise ValueError(message)


def read_allowance(path: Path) -> Allowance:
    """Read the reviewed config of per-module dependency allowances.

    It maps a module to the `direct` and `transitive` dependencies it may bring,
    and the `reason` it is worth them. An existing module can use its transitive
    allowance for modules newly reachable from it and new to the workspace.
    """
    allowance: Allowance = json.loads(path.read_text(encoding="utf-8"))
    for name, entry in allowance.items():
        if not str(entry.get("reason", "")).strip():
            message = f"{path} lists {name} without a reason"
            raise ValueError(message)
    return allowance


def transitive_growth_allowance(
    base: Report, head: Report, existing: set[str], allowance: Allowance
) -> int:
    base_graph, head_graph = base.get("graph"), head.get("graph")
    if base_graph is None or head_graph is None:
        return 0
    new = set(head_graph["modules"]).difference(base_graph["modules"])
    dependencies = head_graph["dependencies"]
    claims: list[list[str]] = []
    for name in sorted(existing & allowance.keys()):
        candidates = sorted(new.intersection(dependencies.get(name, ())))
        limit = int(allowance[name]["transitive"])
        claims.extend([candidates] * min(limit, len(candidates)))

    # Match each allowance slot to a distinct new module. Reassign a shared
    # module when its current slot can cover another candidate instead.
    assigned: dict[str, int] = {}

    def assign(slot: int, seen: set[str]) -> bool:
        for name in claims[slot]:
            if name in seen:
                continue
            seen.add(name)
            if name not in assigned or assign(assigned[name], seen):
                assigned[name] = slot
                return True
        return False

    return sum(assign(slot, set()) for slot in range(len(claims)))


def dependency_failures(
    base: Report,
    head: Report,
    body: str | None,
    allowance: Allowance,
) -> list[str]:
    previous = set(base.get("dependencies", ()))
    current = set(head.get("dependencies", ()))
    added = current - previous
    failures = []
    for metric, unit, target, key in DEPENDENCY_BUDGETS:
        extra = sum(int(allowance[name][key]) for name in added & allowance.keys())
        if key == "transitive":
            extra += transitive_growth_allowance(
                base, head, current & previous, allowance
            )
        ceiling = max(target, base["totals"][metric] + extra)
        if (count := head["totals"][metric]) > ceiling:
            failures.append(f"{count} {unit} (ceiling {ceiling})")
    if body is not None:
        # A new major-version path of a module already in the base is a bump,
        # which Renovate makes without a body to hold a justification line.
        known = {MAJOR_VERSION.sub("", name) for name in previous}
        unrecognized = sorted(n for n in added if MAJOR_VERSION.sub("", n) not in known)
        failures.extend(
            f"{name} is a new dependency without a justification line"
            for name in unjustified(unrecognized, body)
        )
    return failures


def go_report(go: list[str], body: str | None, allowance: Allowance) -> int:
    go_base, go_head = (snapshot(Path(path)) for path in go)
    for path, report in zip(go, (go_base, go_head), strict=True):
        require_dependencies(report, path)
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
    violations = [
        *go_head.get("violations", []),
        *dependency_failures(go_base, go_head, body, allowance),
    ]
    sys.stderr.writelines(f"{violation}\n" for violation in violations)
    return int(bool(failures or violations))


def history(log: Path, root: Path) -> str:
    # The log is `git log --name-only --format=%x00`. Advisory: it never gates.
    changes = commits(log.read_text(encoding="utf-8"))
    complexity = {
        name: (root / name).read_bytes().count(b"\n")
        for name in set().union(*changes)
        if (root / name).is_file()
    }
    return ranking(changes, complexity)


def drift(argv: list[str]) -> str:
    """Report the documentation drift of the Go tool. Advisory: it never gates.

    The files are go.work, the Structurizr workspace, the go-arch-lint file and
    the building block view, then one or more MODULE directories of the tool,
    relative to the repository root.
    """
    paths, scope = argv[:4], set(argv[4:])
    if not scope:
        msg = "--drift takes four files and at least one MODULE"
        raise ValueError(msg)
    work, workspace, config, view = (
        Path(path).read_text(encoding="utf-8") for path in paths
    )
    return drift_section(work, workspace, config, view, scope)


def main(argv: list[str]) -> int:
    if argv[:1] == ["--history"]:
        sys.stdout.write(history(Path(argv[1]), Path(argv[2])))
        return 0
    if argv[:1] == ["--api"]:
        # Each argument is MODULE_PATH=FILE, the text of `apidiff` for that
        # module. Advisory: a breaking change is reported, never gated.
        paths = dict(argument.split("=", 1) for argument in argv[1:])
        texts = {m: Path(f).read_text(encoding="utf-8") for m, f in paths.items()}
        sys.stdout.write(api_section(texts))
        return 0
    if argv[:1] == ["--drift"]:
        sys.stdout.write(drift(argv[1:]))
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
    # A pull request body, when given, must justify each new Go dependency.
    body = None
    if "--pr-body" in argv:
        position = argv.index("--pr-body")
        body = Path(argv[position + 1]).read_text(encoding="utf-8")
        del argv[position : position + 2]
    # A reviewed config in the base tree may allow a module more dependencies
    # than the targets. It comes from the base, so a change never weakens its
    # own control. A `.json` positional is a Go snapshot, not a tree.
    allowance: Allowance = {}
    config = Path(argv[0]) / "dependency_allowance.json"
    if Path(argv[0]).is_dir() and config.is_file():
        allowance = read_allowance(config)
    base, head = (snapshot(Path(path)) for path in argv)
    for name, report in (("base", base), ("head", head)):
        data = json.dumps(report, indent=2, sort_keys=True)
        Path(f"{name}.json").write_text(data + "\n", encoding="utf-8")
    sys.stdout.write(difference(base, head))
    sys.stdout.write(f"\nMedian test reach: {median_test_reach(head):g}\n")
    if go:
        return go_report(go, body, allowance)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
