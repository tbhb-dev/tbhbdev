"""Select and render the Go section of an evaluation brief."""

import re
from pathlib import PurePosixPath
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

_GO_INPUTS = {
    "go.mod",
    "go.sum",
    ".golangci.yml",
    ".go-arch-lint.yml",
    "go-lint-baselines.toml",
}
_SHARED = {
    "go.work",
    "go.work.sum",
    ".go-arch-lint.yml",
    ".golangci.yml",
    "factory/go.bzl",
}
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


def render(kind: str, workspace: Path, paths: list[str], tracked: list[str]) -> str:
    """Render the section with checkout paths and labels for the selected change."""
    files = _checkout_paths(tracked)
    changed = _checkout_paths(paths)
    inputs = {p for p in files | changed if p.suffix == ".go" or p.name in _GO_INPUTS}
    go_packages = {p.parent for p in inputs}
    selected = {
        p
        for p in changed
        if p.as_posix() in _SHARED
        or p.is_relative_to(_GO_RULES)
        or (p.parent in go_packages and p.name == "BUILD.bazel")
        or (p.suffix == ".bzl" and p.name.startswith("go_"))
        or p.is_relative_to(_CLI_MODULE / "go_checks")
    }
    selected.update(
        p for p in inputs if p in changed or changed.intersection(p.parents)
    )
    if not selected:
        return ""
    modules = {
        root
        for p in selected
        if (root := next((d for d in p.parents if d / "go.mod" in files), None))
        is not None
    }
    packages = {p.parent for p in selected} | modules
    cli = any(p.is_relative_to(root) for p in selected for root in _CLI_MODULES)
    if _CLI_MODULE in modules:
        packages.add(_CLI_MODULE / "go_checks")
    title, instructions = _SECTIONS[kind]
    pages = _STANDARDS + (_CLI_STANDARDS if cli else ())
    lines = [f"\n\n## {title}", "", instructions, "", "Cite applicable rules by ID."]
    lines.extend(f"- `docs/standards/{page}`" for page in pages)
    if modules:
        lines.extend(("", "Read the affected module declarations."))
        lines.extend(f"- `{root / 'go.mod'}`" for root in sorted(modules))
    if cli:
        architecture = _CLI_MODULE / "docs/architecture"
        docs = sorted(
            p for p in files if p.is_relative_to(architecture) and p.suffix == ".md"
        )
        lines.extend(("", "Read the command-line architecture guidance."))
        lines.extend(f"- {page}" for page in ([f"`{p}`" for p in docs] or _CLI_DESIGN))
    labels = {"//:gazelle_test"}
    for package in packages:
        build = package / "BUILD.bazel"
        if build in files:
            prefix = "" if not package.parts else package.as_posix()
            targets = _GO_TEST.findall((workspace / build).read_text(encoding="utf-8"))
            labels.update(f"//{prefix}:{test or fmt}" for test, fmt in targets)
    lines.extend(("", "Bazel checks for this change"))
    lines.extend(f"- `{label}`" for label in sorted(labels))
    return "\n".join(lines) + "\n"
