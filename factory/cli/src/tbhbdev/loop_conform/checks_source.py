# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Checks K10 and K18, run over the loop's Python source from its syntax tree.

The loop is a file or a directory; every `.py` file under it is parsed and
never run. A file that does not parse fails the check.
"""

import ast
from typing import TYPE_CHECKING, TypeGuard
lazy from pathlib import Path

from tbhbdev.loop_conform import command

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator

# The `subprocess` functions that take a `timeout` argument.
TIMEOUT_FUNCTIONS = frozenset({"run", "call", "check_call", "check_output"})


def sources(loop: Path) -> list[Path]:
    """Return the Python files of the loop, in path order."""
    return [loop] if loop.is_file() else sorted(loop.rglob("*.py"))


def is_rc(node: ast.expr | None) -> TypeGuard[ast.Constant]:
    return isinstance(node, ast.Constant) and node.value == "rc"


def rc_lines(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Yield the line and kind of each `rc` key and `--rc` option."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            yield from ((key.lineno, "rc key") for key in node.keys if is_rc(key))
        elif isinstance(node, ast.Subscript) and is_rc(node.slice):
            yield node.lineno, "rc key"
        elif isinstance(node, ast.keyword) and node.arg == "rc":
            yield node.value.lineno, "rc key"
        elif (
            isinstance(node, ast.Constant)
            and isinstance(node.value, str)
            and (node.value == "--rc" or node.value.startswith("--rc="))
        ):
            yield node.lineno, "--rc option"


def subprocess_names(tree: ast.AST) -> tuple[set[str], dict[str, str]]:
    """Return the names bound to `subprocess` and to its timeout functions."""
    modules: set[str] = set()
    functions: dict[str, str] = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules.update(
                alias.asname or alias.name
                for alias in node.names
                if alias.name == "subprocess"
            )
        elif isinstance(node, ast.ImportFrom) and node.module == "subprocess":
            functions.update(
                (alias.asname or alias.name, alias.name)
                for alias in node.names
                if alias.name in TIMEOUT_FUNCTIONS
            )
    return modules, functions


def untimed_lines(tree: ast.AST) -> Iterator[tuple[int, str]]:
    """Yield the line and name of each `subprocess` call with no `timeout`."""
    modules, functions = subprocess_names(tree)
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if (
            isinstance(func, ast.Attribute)
            and isinstance(func.value, ast.Name)
            and func.value.id in modules
            and func.attr in TIMEOUT_FUNCTIONS
        ):
            name = f"subprocess.{func.attr}"
        elif isinstance(func, ast.Name) and func.id in functions:
            name = f"subprocess.{functions[func.id]}"
        else:
            continue
        if not any(keyword.arg == "timeout" for keyword in node.keywords):
            yield node.lineno, f"{name} without timeout"


def scan(
    loop: Path, find: Callable[[ast.AST], Iterator[tuple[int, str]]], pass_reason: str
) -> command.Result:
    """Run FIND over each source file and report every hit as `path:line: what`."""
    hits: list[str] = []
    for path in sources(loop):
        shown = path.relative_to(loop) if path != loop else path
        try:
            tree = ast.parse(path.read_text("utf-8"), filename=str(path))
        except SyntaxError as error:
            hits.append(f"{shown}:{error.lineno or 1}: does not parse")
            continue
        hits.extend(f"{shown}:{line}: {what}" for line, what in sorted(set(find(tree))))
    if hits:
        return command.Result("FAIL", "; ".join(hits))
    return command.Result("PASS", pass_reason)


def k10(loop: Path) -> command.Result:
    """K10: the loop's source has no `rc` key and no `--rc` option."""
    return scan(loop, rc_lines, "no rc key or --rc option")


def k18(loop: Path) -> command.Result:
    """K18: every `subprocess` call in the loop's source has a `timeout`."""
    return scan(loop, untimed_lines, "every subprocess call has a timeout")
