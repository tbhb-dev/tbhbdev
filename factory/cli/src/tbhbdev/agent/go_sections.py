"""Select and render the Go section of an evaluation brief."""

import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

from tbhbdev.agent.model import Invalid, Profile

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.agent.model import RunRequest

SNAPSHOT = ".git/tbhbdev-go-brief-paths"
_GO_INPUTS = {
    "go.mod",
    "go.sum",
    ".golangci.yml",
    ".go-arch-lint.yml",
    "go-lint-baselines.toml",
}
_SHARED = frozenset(
    map(
        PurePosixPath,
        (
            "go.work",
            "go.work.sum",
            ".go-arch-lint.yml",
            ".golangci.yml",
            "factory/go.bzl",
        ),
    )
)
_GO_RULES = PurePosixPath("lib/rules/go")
_CLI_MODULE = PurePosixPath("factory/cli")
_CLI_MODULES = (
    _CLI_MODULE,
    PurePosixPath("factory/config"),
    PurePosixPath("factory/x"),
)
_GO_TEST = re.compile(
    r"^(?:(?:go_\w*test|gobco_test|golangci_lint_test|govulncheck_test)\(\s*"
    r'name\s*=\s*"([\w.-]+)"|\s*name\s*=\s*"(go_format_test)")',
    re.MULTILINE,
)
_STANDARDS = ("go.md", "go-boundaries.md", "go-testing.md", "go-performance.md")
_CLI_STANDARDS = ("ux-cli-human.md", "ux-cli-agent.md", "configuration.md")
_DESIGN = "factory/docs/designs/go-cli-bootstrap"
_CLI_DESIGN = (
    f"A2 `{_DESIGN}/E-modules-and-bazel.md`",
    f"A5 `{_DESIGN}/J-boundaries.md`",
    f"A6 `{_DESIGN}/C-output-and-errors.md`",
    f"A8 `{_DESIGN}/D-configuration.md`",
)
_SECTIONS = {
    "build": (
        "Go build",
        (
            "Before editing, record the property, its kind (safety or liveness), "
            "assumptions and witness. State the caller contract. Keep parsing and "
            "dispatch in the command, policy and interfaces in the domain, and I/O "
            "in adapters. Use the existing runner and test helpers. Declare changed "
            "package edges. Exercise the real caller and record each Verification "
            "result and target."
        ),
    ),
    "review": (
        "Go review",
        (
            "Within the assigned tier and round, trace changed command, domain and "
            "adapter edges. Check settings origins, error and exit mapping, streams, "
            "the stated property and its witness. Compare the Gazelle and Bazel "
            "evidence for the listed targets with the PR's Verification, coverage and "
            "budgets. Cite the path, observed behavior and check for each finding."
        ),
    ),
    "ci_fix": (
        "Go CI fix",
        (
            "Reproduce the failing label with `bazelisk test <failing-label> "
            "--test_output=errors`. Fix the import edge, analyzer finding, stale "
            "input, property or budget that caused it. Compare budget measurements "
            "with the pinned baseline. Inspect the Gazelle diff, rerun the failing "
            "label and run the affected checks below. Record the before and after "
            "results."
        ),
    ),
}


def _checkout_paths(names: list[str]) -> set[PurePosixPath]:
    return {
        path
        for name in names
        if name
        if not (path := PurePosixPath(name)).is_absolute() and ".." not in path.parts
    }


def evaluation(request: RunRequest) -> tuple[str, str | None] | None:
    """Return the Go evaluation template and the optional PR base."""
    attributes = dict(request.attributes)
    if attributes.get("tbhb.brief.go-sections") != "true":
        return None
    if request.profile is Profile.REVIEW:
        kind = "review"
    elif request.profile is Profile.BUILD:
        if request.role != "ci_fix":
            return "build", None
        kind = "ci_fix"
    else:
        return None
    if not (base := attributes.get("tbhb.brief.go-base")):
        message = (
            "Go evaluation reviews and CI fixes need --attr tbhb.brief.go-base=REF"
        )
        raise Invalid(message)
    return kind, base


def _select(
    changed: set[PurePosixPath], files: set[PurePosixPath]
) -> set[PurePosixPath]:
    inputs = {p for p in files | changed if p.suffix == ".go" or p.name in _GO_INPUTS}
    go_packages = {p.parent for p in inputs}
    selected = changed & (inputs | _SHARED)
    selected.update(p for p in inputs if changed.intersection(p.parents))
    selected.update(
        p
        for p in changed
        if p.is_relative_to(_GO_RULES) or p.is_relative_to(_CLI_MODULE / "go_checks")
    )
    selected.update(
        p for p in changed if p.name == "BUILD.bazel" and p.parent in go_packages
    )
    selected.update(
        p for p in changed if p.name.startswith("go_") and p.suffix == ".bzl"
    )
    return selected


def _labels(
    workspace: Path, files: set[PurePosixPath], packages: set[PurePosixPath]
) -> list[str]:
    labels = {"//:gazelle_test"}
    for package in packages:
        build = package / "BUILD.bazel"
        if build in files:
            prefix = "" if not package.parts else package.as_posix()
            targets = _GO_TEST.findall((workspace / build).read_text(encoding="utf-8"))
            labels.update(f"//{prefix}:{test or fmt}" for test, fmt in targets)
    return sorted(labels)


def _pages(files: set[PurePosixPath], *, cli: bool) -> list[str]:
    standards = _STANDARDS + (_CLI_STANDARDS if cli else ())
    pages = [f"- `docs/standards/{page}`" for page in standards]
    if cli:
        architecture = _CLI_MODULE / "docs/architecture"
        docs = sorted(
            p for p in files if p.is_relative_to(architecture) and p.suffix == ".md"
        )
        pages.extend(("", "Read the command-line architecture guidance."))
        pages.extend(f"- {page}" for page in ([f"`{p}`" for p in docs] or _CLI_DESIGN))
    return pages


def _modules(
    selected: set[PurePosixPath], files: set[PurePosixPath]
) -> set[PurePosixPath]:
    roots = {p.parent for p in files if p.name == "go.mod"}
    modules: set[PurePosixPath] = set()
    for path in selected:
        for parent in path.parents:
            if parent in roots:
                modules.add(parent)
                break
    return modules


def render(kind: str, workspace: Path, paths: list[str], tracked: list[str]) -> str:
    """Render the section with checkout paths and labels for the selected change."""
    files = _checkout_paths(tracked)
    if not (selected := _select(_checkout_paths(paths), files)):
        return ""
    modules = _modules(selected, files)
    packages = {p.parent for p in selected} | modules
    cli = any(p.is_relative_to(root) for p in selected for root in _CLI_MODULES)
    if _CLI_MODULE in modules:
        packages.add(_CLI_MODULE / "go_checks")
    title, instructions = _SECTIONS[kind]
    lines = [f"\n\n## {title}", "", instructions, "", "Cite applicable rules by ID."]
    lines.extend(_pages(files, cli=cli))
    if modules:
        lines.extend(("", "Read the affected module declarations."))
        lines.extend(f"- `{root / 'go.mod'}`" for root in sorted(modules))
    lines.extend(("", "Bazel checks for this change"))
    lines.extend(f"- `{label}`" for label in _labels(workspace, files, packages))
    return "\n".join(lines) + "\n"
