# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify the CUE environment registry against docs and Python/Go readers."""

import ast
import json
import shutil
import subprocess
from pathlib import Path
from typing import cast
lazy from collections.abc import Set as AbstractSet

import pytest

SCHEMA_PATH = Path("schemas/environment.cue")
DOC_PATH = Path("docs/reference/environment.md")
SRC_ROOT = Path("src/tbhbdev")
SECTION_MARKER = "## Settings and loader controls"
FILE_LAYERS = frozenset({"system", "user", "repository", "local", "worktree"})
ENV_NAMES = frozenset({"os.environ", "env", "environ", "resolved_env"})
GO_READS = frozenset(
    {
        "GH_CONFIG_DIR",
        "GIT_COMMON_DIR",
        "GIT_DIR",
        "GIT_WORK_TREE",
        "HOME",
        "PATH",
        "PGDATABASE",
        "PGHOST",
        "PGPORT",
        "PGUSER",
        "TBHBDEV_CONFIG",
        "TBHBDEV_GITHUB_TIMEOUT",
        "TBHBDEV_NO_USER_CONFIG",
        "TBHBDEV_RUN_LOG",
        "TBHBDEV_RUN_STAMP_DIR",
        "XDG_CACHE_HOME",
        "XDG_CONFIG_DIRS",
        "XDG_CONFIG_HOME",
        "XDG_DATA_HOME",
        "XDG_STATE_HOME",
    }
)


def _load_registry() -> list[dict[str, object]]:
    cue = shutil.which("cue")
    assert cue is not None, "cue binary not found on PATH"
    res = subprocess.run(
        [cue, "export", "--out", "json", str(SCHEMA_PATH)],
        check=True,
        capture_output=True,
        text=True,
    )
    entries = cast("list[dict[str, object]]", json.loads(res.stdout)["variables"])
    seen: set[str] = set()
    for entry in entries:
        name = str(entry["name"])
        assert name not in seen, f"duplicate variable: {name}"
        seen.add(name)
        if entry["sensitive"] and not entry["secret_ref"]:
            assert not (set(cast("list[str]", entry["layers"])) & FILE_LAYERS)
    return entries


def _format_row(e: dict[str, object]) -> str:
    layers = ", ".join(f"`{x}`" for x in cast("list[str]", e["layers"])) or "none"
    sec = "Yes" if e["secret_ref"] else ("No (raw)" if e["sensitive"] else "No")
    st = (
        "planned"
        if e["planned"]
        else ("dropped" if e["kind"] == "dropped" else "active")
    )
    if e["name"] == "OP_SERVICE_ACCOUNT_" + "TOKEN":
        st = f"{st} <!-- gitleaks:allow -->"
    cells = [
        f"`{e['name']}`",
        f"`{e['key']}`",
        f"`{e['kind']}`",
        str(e["type"]),
        str(e["absent"]),
        str(e["owner"]),
        layers,
        sec,
        st,
    ]
    return "| " + " | ".join(cells) + " |"


def render_reference(entries: list[dict[str, object]]) -> str:
    """Render deterministic Markdown reference tables from registry entries."""
    hdr = (
        "| Variable | Go key or disposition | Kind | Type | "
        "Default when absent | Owning command | Layers | Secret ref | Status |"
    )
    sep = "| --- | --- | --- | --- | --- | --- | --- | --- | --- |"
    lines: list[str] = []
    for heading, sec in (
        ("## Settings and loader controls", "settings"),
        ("## Run and harness environment", "runtime"),
    ):
        rows = sorted(
            (e for e in entries if e["section"] == sec), key=lambda x: str(x["name"])
        )
        lines.extend([heading, "", hdr, sep, *[_format_row(e) for e in rows], ""])
    return "\n".join(lines)


def check_reference_freshness(entries: list[dict[str, object]], doc_text: str) -> None:
    """Fail if the committed reference doc does not match the generated tables."""
    _, marker, actual_tail = doc_text.partition(SECTION_MARKER)
    assert marker == SECTION_MARKER, "missing settings section in reference doc"
    assert marker + actual_tail == render_reference(entries), "reference is stale"


def _eval_binop_or_call(node: ast.AST, env_map: dict[str, object]) -> object:
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _eval_const(node.left, env_map), _eval_const(node.right, env_map)
        if isinstance(left, str) and isinstance(right, str):
            return left + right
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"frozenset", "set", "tuple", "list"}
        and len(node.args) == 1
    ):
        return _eval_const(node.args[0], env_map)
    return None


def _eval_const(node: ast.AST, env_map: dict[str, object]) -> object:
    val: object = None
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        val = node.value
    elif isinstance(node, ast.Name):
        val = env_map.get(node.id)
    elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        val = env_map.get(f"{node.value.id}.{node.attr}")
    elif isinstance(node, (ast.Tuple, ast.List, ast.Set)):
        val = tuple(_eval_const(elt, env_map) for elt in node.elts)
    else:
        val = _eval_binop_or_call(node, env_map)
    return val


def _merge_imports(
    tree: ast.Module, consts: dict[str, dict[str, object]], base: dict[str, object]
) -> dict[str, object]:
    merged = dict(base)
    for stmt in tree.body:
        if not isinstance(stmt, ast.ImportFrom) or not stmt.module:
            continue
        target = consts.get(stmt.module, {})
        for alias in stmt.names:
            name = alias.asname or alias.name
            if alias.name in target:
                merged[name] = target[alias.name]
            for key, val in consts.get(f"{stmt.module}.{alias.name}", {}).items():
                merged[f"{name}.{key}"] = val
    return merged


def _flatten_strings(value: object) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, tuple):
        out: list[str] = []
        for item in cast("tuple[object, ...]", value):
            out.extend(_flatten_strings(item))
        return out
    return []


def _scan_loop(node: ast.AST, local: dict[str, object], found: set[str]) -> None:
    text = ast.unparse(node)
    if "environ" not in text and "env" not in text:
        return
    iters = (
        [node.iter]
        if isinstance(node, ast.For)
        else [g.iter for g in node.generators]
        if isinstance(node, (ast.GeneratorExp, ast.ListComp, ast.SetComp, ast.DictComp))
        else []
    )
    for it in iters:
        found.update(
            s
            for s in _flatten_strings(_eval_const(it, local))
            if s.isupper() and len(s) >= 4
        )


def _scan_call(node: ast.Call, local: dict[str, object], found: set[str]) -> None:
    fn, args = node.func, node.args
    is_get = (
        isinstance(fn, ast.Attribute)
        and fn.attr in {"get", "getenv"}
        and ast.unparse(fn.value) in (ENV_NAMES | {"os"})
        and args
    )
    arg = (
        args[0]
        if is_get
        else (
            args[1]
            if isinstance(fn, ast.Name) and fn.id == "_xdg_dir" and len(args) >= 2
            else None
        )
    )
    if arg is not None and isinstance(val := _eval_const(arg, local), str):
        found.add(val)


def _scan_node(node: ast.AST, local: dict[str, object], found: set[str]) -> None:
    if isinstance(node, ast.Call):
        _scan_call(node, local, found)
        return
    if (
        isinstance(node, ast.Subscript)
        and isinstance(node.ctx, ast.Load)
        and ast.unparse(node.value) in ENV_NAMES
        and isinstance(val := _eval_const(node.slice, local), str)
    ) or (
        isinstance(node, ast.Compare)
        and any(ast.unparse(c) in ENV_NAMES for c in node.comparators)
        and isinstance(val := _eval_const(node.left, local), str)
    ):
        found.add(val)
    else:
        _scan_loop(node, local, found)


def _extract_from_module(tree: ast.Module, consts: dict[str, object]) -> set[str]:
    local = dict(consts)
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Assign)
            and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Tuple)
            and isinstance(val := _eval_const(node.value, local), tuple)
            and len(val) == len(node.targets[0].elts)
        ):
            items = cast("tuple[object, ...]", val)
            for tgt, item in zip(node.targets[0].elts, items, strict=True):
                if isinstance(tgt, ast.Name):
                    local[tgt.id] = item
    found: set[str] = set(_flatten_strings(local.get("DROPPED_ENV")))
    for node in ast.walk(tree):
        _scan_node(node, local, found)
    return found


def extract_python_env_reads(src_root: Path) -> set[str]:
    """Extract environment variable names read or filtered in Python sources.

    The testing package is test infrastructure and stays out of the wheel, so
    the product's environment contract does not cover its reads.
    """
    trees: dict[str, ast.Module] = {}
    consts: dict[str, dict[str, object]] = {}
    for path in sorted(src_root.rglob("*.py")):
        if "testing" in path.relative_to(src_root).parts[:1]:
            continue
        rel = path.relative_to(src_root.parent).with_suffix("")
        mod = ".".join(rel.parts).removesuffix(".__init__")
        tree = ast.parse(path.read_text(encoding="utf-8"))
        trees[mod] = tree
        local: dict[str, object] = {}
        for stmt in tree.body:
            if (
                isinstance(stmt, ast.Assign)
                and len(stmt.targets) == 1
                and isinstance(stmt.targets[0], ast.Name)
                and (val := _eval_const(stmt.value, local)) is not None
            ):
                local[stmt.targets[0].id] = val
        consts[mod] = local
    merged = {m: _merge_imports(t, consts, consts[m]) for m, t in trees.items()}
    return set().union(*(_extract_from_module(t, merged[m]) for m, t in trees.items()))


def check_schema_coverage(
    entries: list[dict[str, object]],
    python_reads: AbstractSet[str],
    go_reads: AbstractSet[str],
) -> None:
    """Fail on reads outside the schema or active schema keys without a reader."""
    by_name = {str(entry["name"]): entry for entry in entries}
    for name in sorted(python_reads):
        assert name in by_name, f"Python read outside schema: {name}"
    for name in sorted(go_reads):
        assert name in by_name, f"Go read outside schema: {name}"
    for entry in entries:
        name = str(entry["name"])
        assert not entry["python"] or name in python_reads, f"{name} lacks Python"
        assert not entry["go"] or name in go_reads, f"{name} lacks Go"
        assert entry["planned"] or entry["python"] or entry["go"], (
            f"{name} has no reader"
        )


def test_generated_reference_is_up_to_date() -> None:
    check_reference_freshness(_load_registry(), DOC_PATH.read_text(encoding="utf-8"))


def test_stale_reference_fails() -> None:
    stale = DOC_PATH.read_text(encoding="utf-8").replace(
        "| `TBHBDEV_GITHUB_TIMEOUT` |", "| `STALE` |"
    )
    with pytest.raises(AssertionError, match="stale"):
        check_reference_freshness(_load_registry(), stale)


def test_schema_key_without_reader_fails() -> None:
    entries = _load_registry()
    extra = {**entries[0], "name": "X", "planned": False, "python": False, "go": False}
    with pytest.raises(AssertionError, match="has no reader"):
        check_schema_coverage(
            [*entries, extra], extract_python_env_reads(SRC_ROOT), GO_READS
        )


def test_read_outside_schema_fails() -> None:
    with pytest.raises(AssertionError, match="outside schema"):
        check_schema_coverage(
            _load_registry(), extract_python_env_reads(SRC_ROOT) | {"OUTSIDE"}, GO_READS
        )


def test_python_lists_match_including_constants_and_filtered_names() -> None:
    reads = extract_python_env_reads(SRC_ROOT)
    check_schema_coverage(_load_registry(), reads, GO_READS)
    assert {
        "OP_SERVICE_ACCOUNT_" + "TOKEN",
        "TBHBDEV_BAZEL_REAL",
        "TBHB_HARNESS_VERSION",
    } <= reads
    assert {"GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST"} <= reads
