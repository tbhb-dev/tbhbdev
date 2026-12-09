"""Check the test double scan reads every Python file under the CLI tests."""

import re
from pathlib import Path

TESTS = next(
    parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "tests" and parent.parent.name == "cli"
)
LABEL = re.compile(r'"//factory/cli/tests(/[^":]+)?:([^"]+)"')


def build_labels(package: str) -> list[tuple[str, str]]:
    """List the (package, name) pairs a package's BUILD file quotes."""
    text = (TESTS / package / "BUILD.bazel").read_text()
    return [(found.group(1) or "", found.group(2)) for found in LABEL.finditer(text)]


def reachable_labels() -> set[tuple[str, str]]:
    """Follow package_files filegroups from the CLI tests package."""
    seen = {""}
    pending = [""]
    labels: set[tuple[str, str]] = set()
    while pending:
        for package, name in build_labels(pending.pop()):
            labels.add((package, name))
            if name == "package_files" and package.lstrip("/") not in seen:
                seen.add(package.lstrip("/"))
                pending.append(package.lstrip("/"))
    return labels


def test_scan_inputs_reach_every_python_file() -> None:
    labels = reachable_labels()
    packages = {
        package.lstrip("/") for package, name in labels if name == "package_files"
    }
    missed = []
    for path in sorted(TESTS.rglob("*.py")):
        directory = path.parent.relative_to(TESTS).as_posix()
        directory = "" if directory == "." else directory
        owner = TESTS / directory / "BUILD.bazel"
        if not directory or 'name = "package_files"' in owner.read_text():
            reached = not directory or directory in packages
        else:
            reached = (f"/{directory}", path.name) in labels
        if not reached:
            missed.append(path.relative_to(TESTS).as_posix())
    assert missed == []
