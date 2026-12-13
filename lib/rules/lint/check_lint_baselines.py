# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

# ruff: noqa: INP001
"""Reject growing lint allowances between the merge base and the PR head."""

import argparse
import ast
import json
import os
import re
import subprocess  # nosec B404
import sys
import tokenize
import tomllib
import zlib
from codecs import BOM_UTF8
from collections import Counter
from io import BytesIO
from pathlib import Path
from typing import cast

from lint.private.git_read import GitError, git_output
from lint.private.instruction_budgets import check_instruction_budgets

type Ceilings = dict[tuple[str, str], int]
type Metrics = tuple[dict[str, int], Counter[str]]
type TomlDocument = dict[str, object]


MODULE_LIMIT = "max-module-lines"
TEST_LIMIT = "max-test-lines"
LAYERS = "layers"
IGNORED_DRAFT = ".github/PULL_REQUEST_DRAFT.md"
ENTRY_BASELINES = {
    "efficiency_baseline.txt",
    "test_doubles_baseline.txt",
    "test_tree_imports_baseline.txt",
}
CONFIG_PATH = re.compile(r"factory/[^/]+/(pyproject\.toml|go-lint-baselines\.toml)")
NOQA = re.compile(r"#\s*(?:(?:ruff|flake8):\s*)?noqa\b(?::\s*(.*))?", re.IGNORECASE)
CODES = re.compile(r"[A-Z]+\d+(?:[\s,]+[A-Z]+\d+)*", re.IGNORECASE)
NOLINT = re.compile(r"//[ \t]*nolint(?=$|[ \t:]|//)(?::([^/]*))?")
GO_GENERATED = re.compile(r"// Code generated .* DO NOT EDIT\.")
OVERSIZE = re.compile(r"(.+): (\d+) code lines \(ceiling (\d+)\)")
GO_TOKEN = re.compile(
    r"""//[^\n]*|/\*[\s\S]*?\*/|`[^`]*`|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'"""
)


def project_ceilings(doc: TomlDocument) -> Ceilings | None:
    tool = cast("TomlDocument", doc.get("tool", {}))
    imports = tool.get("importlinter")
    if imports is None:
        return None
    contracts = cast("dict[str, list[TomlDocument]]", imports)["contracts"]
    ceilings = Counter(
        (cast("str", contract["id"]), edge)
        for contract in contracts
        for edge in cast("list[str]", contract.get("ignore_imports", []))
    )
    # A layers contract records a fingerprint of its layers, so a change to
    # them is visible to growth().
    for contract in contracts:
        if LAYERS in contract:
            layers = "\n".join(cast("list[str]", contract[LAYERS]))
            ceilings[cast("str", contract["id"]), LAYERS] = zlib.crc32(layers.encode())
    limits = cast("dict[str, int] | None", tool.get("lint-baselines"))
    if limits is None:
        # Older revisions kept the module limit in Pylint's format table.
        pylint = cast("dict[str, dict[str, int]]", tool["pylint"])
        ceilings["lint-baselines", MODULE_LIMIT] = pylint["format"][MODULE_LIMIT]
    else:
        for key in (MODULE_LIMIT, TEST_LIMIT):
            ceilings["lint-baselines", key] = limits[key]
    return dict(ceilings)


def remove_docstrings(tree: ast.Module, lines: list[str]) -> None:
    for node in ast.walk(tree):
        if not isinstance(
            node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)
        ):
            continue
        if ast.get_docstring(node, clean=False) is None:
            continue
        statement = node.body[0]
        first = statement.lineno - 1
        last = cast("int", statement.end_lineno) - 1
        # AST columns are UTF-8 byte offsets, even for other source encodings.
        prefix = lines[first].encode()[: statement.col_offset].decode()
        suffix = lines[last].encode()[statement.end_col_offset :].decode()
        lines[first] = prefix
        lines[first + 1 : last + 1] = [""] * (last - first)
        lines[last] += suffix.lstrip().removeprefix(";")


def source_metrics(content: bytes) -> tuple[int, Counter[str]]:
    content = content.replace(b"\r\n", b"\n").replace(b"\r", b"\n")
    tokens = tokenize.tokenize(BytesIO(content).readline)
    lines = content.removeprefix(BOM_UTF8).decode(next(tokens).string).split("\n")
    counts: Counter[str] = Counter()
    for token in tokens:
        if token.type != tokenize.COMMENT:
            continue
        row, column = token.start
        lines[row - 1] = lines[row - 1][:column]
        if not (directive := NOQA.search(token.string)):
            continue
        codes = CODES.match(directive[1] or "")
        counts.update(
            set(re.findall(r"[A-Z]+\d+", codes[0].upper())) if codes else {"all"}
        )
    remove_docstrings(ast.parse(content), lines)
    return sum(1 for line in lines if line.strip()), counts


def classify_go_source(text: str) -> tuple[str, list[str]] | None:
    # Match literals with comments so comment markers inside literals stay code.
    code: list[str] = []
    line_comments: list[str] = []
    end = 0
    for token in GO_TOKEN.finditer(text):
        start = token.start()
        code.append(text[end:start])
        end = token.end()
        value = token[0]
        if value.startswith("//"):
            if (
                GO_GENERATED.fullmatch(value)
                and (start == 0 or text[start - 1] == "\n")
                and not any(part.strip() for part in code)
            ):
                return None
            line_comments.append(value)
        elif value.startswith("/*"):
            code.append("\n" * value.count("\n"))
        else:
            code.append(value)
    code.append(text[end:])
    return "".join(code), line_comments


def go_source_metrics(content: bytes) -> tuple[int, Counter[str]] | None:
    text = content.decode("utf-8-sig").replace("\r\n", "\n")
    classified = classify_go_source(text)
    if classified is None:
        return None
    code, line_comments = classified
    counts: Counter[str] = Counter()
    for comment in line_comments:
        if directive := NOLINT.match(comment):
            names = {name.strip().lower() for name in (directive[1] or "").split(",")}
            counts.update(names - {""} or {"(bare)"})
    return sum(1 for line in code.split("\n") if line.strip()), counts


def project_metrics(
    root: Path, revision: str, project: str, *, is_python: bool
) -> Metrics:
    paths = [f"{project}/src", f"{project}/tests"] if is_python else [project]
    suffix = b".py" if is_python else b".go"
    measure = source_metrics if is_python else go_source_metrics
    entries = git_output(root, "ls-tree", "-rz", "--full-tree", revision, "--", *paths)
    lengths: dict[str, int] = {}
    counts: Counter[str] = Counter()
    for entry in entries.split(b"\0")[:-1]:
        metadata, path = entry.split(b"\t", 1)
        if metadata.startswith(b"100") and path.endswith(suffix):
            content = git_output(
                root, "cat-file", "blob", metadata.split()[-1].decode()
            )
            if (metrics := measure(content)) is not None:
                lines, file_counts = metrics
                lengths[os.fsdecode(path)] = lines
                counts.update(file_counts)
    return lengths, counts


def file_growth(
    project: str, limits: Ceilings, before: Metrics, after: Metrics, *, is_python: bool
) -> list[str]:
    old_lengths, old_counts = before
    lengths, counts = after
    errors = []
    for path, lines in lengths.items():
        is_test = (
            path.startswith(f"{project}/tests/")
            if is_python
            else path.endswith("_test.go")
        )
        key = TEST_LIMIT if is_test else MODULE_LIMIT
        ceiling = max(limits["lint-baselines", key], old_lengths.get(path, 0))
        if lines > ceiling:
            errors.append(f"{path}: {lines} code lines (ceiling {ceiling})")
    suppression = "noqa" if is_python else "nolint"
    for rule, count in sorted(counts.items()):
        ceiling = old_counts[rule]
        if count > ceiling:
            errors.append(
                f"{project}: {rule} has {count} {suppression} suppressions"
                f" (ceiling {ceiling})"
            )
    return errors


def growth(before: Ceilings, after: Ceilings) -> list[str]:
    # Tightening a contract's layers may expose imports that the new layers
    # forbid, so those can be recorded in the same change that tightens them.
    tightened = {
        section
        for (section, key), value in after.items()
        if key == LAYERS and (section, key) in before and before[section, key] != value
    }
    return [
        f"{section} / {key} grew from {before.get((section, key), 0)} to {ceiling}"
        for (section, key), ceiling in sorted(after.items())
        if key != LAYERS
        and section not in tightened
        and ceiling > before.get((section, key), 0)
    ]


def go_ceilings(doc: TomlDocument, path: str) -> Ceilings:
    limits = {}
    for key in (MODULE_LIMIT, TEST_LIMIT):
        limit = doc.get(key)
        if type(limit) is not int or limit <= 0:
            msg = f"{path}: {key} must be a positive integer"
            raise ValueError(msg)
        limits["lint-baselines", key] = limit
    return limits


def read_configs(root: Path, revision: str) -> dict[str, Ceilings]:
    tree = git_output(
        root, "ls-tree", "-rz", "--full-tree", "--name-only", revision, "--", "factory"
    )
    configs = {}
    for path in map(os.fsdecode, tree.split(b"\0")[:-1]):
        if not CONFIG_PATH.fullmatch(path):
            continue
        doc = tomllib.loads(git_output(root, "show", f"{revision}:{path}").decode())
        ceilings = (
            project_ceilings(doc)
            if path.endswith("/pyproject.toml")
            else go_ceilings(doc, path)
        )
        if ceilings is not None:
            configs[path] = ceilings
    return configs


def read_entry_baselines(root: Path, revision: str) -> dict[str, set[str]]:
    """Read baselines with one allowance per line."""
    tree = git_output(
        root,
        "ls-tree",
        "-rz",
        "--full-tree",
        "--name-only",
        revision,
        "--",
        "factory",
        "ops/packages",
    )
    return {
        path: set(git_output(root, "show", f"{revision}:{path}").decode().splitlines())
        for path in map(os.fsdecode, tree.split(b"\0")[:-1])
        if path.rsplit("/", 1)[-1] in ENTRY_BASELINES
    }


def entry_baseline_errors(root: Path, base: str, head: str) -> list[str]:
    """Reject new entries and entries whose files are gone."""
    old_baselines = read_entry_baselines(root, base)
    errors = []
    for path, listed in sorted(read_entry_baselines(root, head).items()):
        by_entry = {entry: entry.partition(": ")[0] for entry in listed}
        existing = set()
        if listed:
            tree = git_output(
                root,
                "ls-tree",
                "-rz",
                "--name-only",
                head,
                "--",
                *sorted(set(by_entry.values())),
            )
            existing = set(map(os.fsdecode, tree.split(b"\0")[:-1]))
        errors.extend(
            f"{path}: stale entry {entry}"
            for entry in sorted(listed)
            if by_entry[entry] not in existing
        )
        if path in old_baselines:
            new = listed - old_baselines[path]
            errors.extend(f"{path}: new entry {name}" for name in sorted(new))
    return errors


def added_draft(root: Path, base: str, head: str) -> list[str]:
    added = git_output(
        root,
        "diff",
        "--name-only",
        "--diff-filter=A",
        "-z",
        base,
        head,
        "--",
        IGNORED_DRAFT,
    )
    return [f"{IGNORED_DRAFT}: ignored draft file added"] if added else []


def renamed_configs(root: Path, base: str, head: str) -> dict[str, str]:
    """Map each renamed project config to the path it had at the base."""
    fields = git_output(
        root, "diff", "--name-status", "-z", "-M", "--diff-filter=R", base, head
    ).split(b"\0")[:-1]
    paths = [os.fsdecode(field) for field in fields]
    return {
        new: old
        for old, new in zip(paths[1::3], paths[2::3], strict=True)
        if CONFIG_PATH.fullmatch(old)
        and CONFIG_PATH.fullmatch(new)
        and old.rsplit("/", 1)[1] == new.rsplit("/", 1)[1]
    }


def check(root: Path, base: str, head: str) -> list[str]:
    base = git_output(root, "merge-base", "--", base, head).decode().strip()
    old_configs = read_configs(root, base)
    renames = renamed_configs(root, base, head)
    for new, old in renames.items():
        # A renamed project keeps its ceilings; only a new project starts at zero.
        # The old path stays listed, so files left behind still report its
        # missing config.
        old_configs[new] = old_configs[old]
    configs = read_configs(root, head)
    errors = (
        added_draft(root, base, head)
        + entry_baseline_errors(root, base, head)
        + check_instruction_budgets(root, base, head)
    )
    for config in sorted(old_configs.keys() | configs.keys()):
        project, filename = config.rsplit("/", 1)
        if config not in configs:
            # A project deleted whole takes its config with it.
            if git_output(root, "ls-tree", "-r", "--name-only", head, "--", project):
                errors.append(f"{config}: missing from {head}")
            continue
        is_python = filename == "pyproject.toml"
        after = configs[config]
        if config in old_configs:
            before = old_configs[config]
            before.setdefault(
                ("lint-baselines", TEST_LIMIT), after["lint-baselines", TEST_LIMIT]
            )
            errors.extend(f"{config}: {error}" for error in growth(before, after))
        old_project = renames.get(config, config).rsplit("/", 1)[0]
        old_lengths, old_counts = project_metrics(
            root, base, old_project, is_python=is_python
        )
        before_metrics = (
            {project + path[len(old_project) :]: n for path, n in old_lengths.items()},
            old_counts,
        )
        errors.extend(
            file_growth(
                project,
                after,
                before_metrics,
                project_metrics(root, head, project, is_python=is_python),
                is_python=is_python,
            )
        )
    return errors


def gh(*args: str, root: Path) -> str:
    return subprocess.run(  # noqa: S603  # nosec B603, B607
        ["gh", *args],  # noqa: S607
        cwd=root,
        check=True,
        capture_output=True,
        text=True,
    ).stdout


def file_split_issues(root: Path, oversized: list[str]) -> None:
    for message in oversized:
        match = cast("re.Match[str]", OVERSIZE.fullmatch(message))
        path, lines, ceiling = match.groups()
        title = f"chore: split {path}"
        body = (
            f"`{path}` has {lines} code lines, over its ceiling of {ceiling}."
            " Split it into smaller modules with no behavior change."
        )
        try:
            search = f"{title} in:title"
            listing = gh(
                *("issue", "list", "--state", "open", "--search", search),
                *("--json", "title"),
                root=root,
            )
            if any(issue["title"] == title for issue in json.loads(listing)):
                continue
            gh("issue", "create", "--title", title, "--body", body, root=root)
        except (OSError, subprocess.CalledProcessError) as error:
            sys.stderr.write(f"lint_baselines: could not file {title!r}: {error}\n")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revisions", nargs=2, metavar=("base", "head"))
    base, head = parser.parse_args().revisions
    root = Path(os.environ.get("BUILD_WORKSPACE_DIRECTORY", "."))
    try:
        errors = check(root, base, head)
    except (GitError, KeyError, SyntaxError, tokenize.TokenError, ValueError) as error:
        sys.stderr.write(f"lint_baselines: {error}\n")
        return 2
    if os.environ.get("GITHUB_EVENT_NAME") == "merge_group":
        # The queue gates main, so a size ceiling files a split issue, not a failure.
        oversized = [error for error in errors if OVERSIZE.fullmatch(error)]
        errors = [error for error in errors if error not in oversized]
        file_split_issues(root, oversized)
    for error in errors:
        sys.stderr.write(f"lint_baselines: {error}\n")
    return int(bool(errors))
