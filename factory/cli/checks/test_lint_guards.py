"""Check CLI import contracts, type names, duplicate types, and support rules."""

import ast
import re
import shutil
import subprocess
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

import pytest

CLI = Path("factory/cli")
CONFIG = CLI / "pyproject.toml"
SOURCE = CLI / "src/tbhbdev"
TESTS = CLI / "tests"
TREE_IMPORT_BASELINE = CLI / "test_tree_imports_baseline.txt"
OPS_PACKAGES = Path("ops/packages")
ACRONYMS = {name.lower(): name for name in ("API", "GH", "JSON", "OS")}
CAPWORDS_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z]?[a-z]+")
GH_TYPE_NAMES = {"GhApi", "GhError", "GhResult", "GhTransport"}
GUARDED_CALLS = {"os.replace", "fcntl.flock"}
LEGACY_JSON_ALIASES = {
    ("content/model.py", "Json"),
    ("gh_app/shim.py", "Json"),
    ("install/model.py", "Json"),
    ("support/hook_input.py", "Json"),
    ("support/json.py", "Json"),
}


@pytest.mark.parametrize(
    ("contract", "module", "target", "statement"),
    [
        ("cli-layers", "runner", "tbhbdev.cli", "from tbhbdev import cli"),
        ("cli-layers", "runner", "tbhbdev.testing", "from tbhbdev import testing"),
        ("cli-layers", "cli", "tbhbdev.testing", "from tbhbdev import testing"),
        (
            "cli-decisions",
            "agent.decisions.run_state",
            "subprocess",
            "import subprocess",
        ),
        (
            "cli-decisions",
            "agent.launch.decisions.bootstrap",
            "subprocess",
            "import subprocess",
        ),
        (
            "cli-decisions",
            "identity.commands",
            "tbhbdev.identity.dispatcher",
            "from tbhbdev.identity import dispatcher",
        ),
        (
            "cli-decisions",
            "identity.models",
            "tbhbdev.identity.dispatcher",
            "from tbhbdev.identity import dispatcher",
        ),
    ],
)
def test_import_contract(
    contract: str, module: str, target: str, statement: str
) -> None:
    path = SOURCE / (module.replace(".", "/") + ".py")
    original = path.read_text(encoding="utf-8")
    config = CONFIG.read_text(encoding="utf-8")
    edge = f"tbhbdev.{module} -> {target}"
    tool = shutil.which("import_linter_test.tool")
    assert tool is not None

    def lint() -> subprocess.CompletedProcess[str]:
        return subprocess.run([tool], text=True, capture_output=True, check=False)

    try:
        path.write_text(f"{original}\n{statement}\n", encoding="utf-8")
        failed = lint()
        assert failed.returncode == 1, failed.stdout + failed.stderr
        assert edge in failed.stdout

        before, marker, after = config.partition(f'id = "{contract}"')
        ignored = after.replace(
            "ignore_imports = [", f'ignore_imports = [\n  "{edge}",', 1
        )
        CONFIG.write_text(before + marker + ignored, encoding="utf-8")
        passed = lint()
        assert passed.returncode == 0, passed.stdout + passed.stderr

        path.write_text(original, encoding="utf-8")
        stale = lint()
        assert stale.returncode == 1, stale.stdout + stale.stderr
        diagnostic = " ".join((stale.stdout + stale.stderr).split())
        assert f"No matches for ignored import {edge}" in diagnostic
    finally:
        path.write_text(original, encoding="utf-8")
        CONFIG.write_text(config, encoding="utf-8")

    shrunk = lint()
    assert shrunk.returncode == 0, shrunk.stdout + shrunk.stderr


@pytest.mark.parametrize(
    ("source", "banned"),
    [
        ("import unittest.mock\n", "unittest.mock"),
        ("from unittest import mock\n", "unittest.mock"),
        ("import mock\n", "mock"),
        ("import freezegun\n", "freezegun"),
        (
            "import unittest\n\n\nclass T(unittest.TestCase):\n    pass\n",
            "unittest.TestCase",
        ),
        ("from unittest import TestCase\n", "unittest.TestCase"),
    ],
)
def test_ruff_bans_mock_freezegun_and_testcase(source: str, banned: str) -> None:
    ruff = shutil.which("ruff")
    assert ruff is not None
    command = [ruff, "check", "--config", str(CONFIG), "--select", "TID251"]
    result = subprocess.run(
        [*command, "--stdin-filename", "planted.py", "-"],
        input=source,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert f"`{banned}` is banned" in result.stdout


def test_pyrefly_fails_a_mock_attribute_read(tmp_path: Path) -> None:
    pyrefly = shutil.which("pyrefly")
    assert pyrefly is not None
    planted = tmp_path / "test_planted.py"
    planted.write_text(
        "from unittest.mock import Mock\n\n\n"
        "def test_planted() -> None:\n"
        "    value = Mock().anything\n"
        "    assert value == 1\n",
        encoding="utf-8",
    )
    result = subprocess.run(
        [pyrefly, "check", "--config", str(CONFIG), str(planted)],
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 1, result.stdout + result.stderr
    assert "implicit `Any`" in result.stdout + result.stderr


def test_every_top_level_package_is_in_one_layer() -> None:
    pyproject = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    contracts = pyproject["tool"]["importlinter"]["contracts"]
    layers_contract = next(c for c in contracts if c["id"] == "cli-layers")
    layers: list[str] = layers_contract["layers"]
    assert layers[-1] == "tbhbdev.support"

    layered: list[str] = []
    for entry in layers:
        for group in entry.split("|"):
            for module in group.split(":"):
                name = module.strip()
                if name.startswith("tbhbdev."):
                    layered.append(name.removeprefix("tbhbdev."))

    packages = sorted(
        path.name
        for path in SOURCE.iterdir()
        if path.is_dir() and (path / "__init__.py").is_file()
    )
    for package in packages:
        parts = sorted(name for name in layered if name.startswith(f"{package}."))
        if parts:
            # A package with one layer per module lists every module, not itself.
            modules = sorted(
                f"{package}.{path.stem}"
                for path in (SOURCE / package).glob("*.py")
                if path.stem != "__init__"
            ) + sorted(
                f"{package}.{path.name}"
                for path in (SOURCE / package).iterdir()
                if path.is_dir() and (path / "__init__.py").is_file()
            )
            modules.sort()
            assert package not in layered
            assert parts == modules, package
        else:
            assert layered.count(package) == 1, package


@pytest.mark.parametrize(
    ("first", "second"),
    [
        ("type First = list[ str ]", "Second = list[str]"),
        ("type First = str | int", "Second = str | int"),
        (
            "type First = tuple[str, int]",
            "from typing import TypeAlias\nSecond: TypeAlias = tuple[str, int]",
        ),
        (
            (
                "from typing import Protocol\n"
                "class First(Protocol):\n    def read(self) -> str: ..."
            ),
            (
                "import typing\n"
                "class Second(typing.Protocol):\n    def read(self) -> str: ..."
            ),
        ),
        (
            "from typing import TypedDict\nclass First(TypedDict):\n    name: str",
            "from typing import TypedDict\nclass Second(TypedDict):\n    name: str",
        ),
    ],
)
def test_copied_definition_reports_both_modules(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, first: str, second: str
) -> None:
    monkeypatch.chdir(tmp_path)
    sources = CLI / "src/tbhbdev"
    sources.mkdir(parents=True)
    CONFIG.touch()
    (sources / "first.py").write_text(first, encoding="utf-8")
    test_unique_type_definitions()

    (sources / "second.py").write_text(second, encoding="utf-8")
    with pytest.raises(AssertionError, match=r"tbhbdev\.first.*tbhbdev\.second"):
        test_unique_type_definitions()


def test_unique_type_definitions() -> None:
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))
    baseline = (
        config.get("tool", {}).get("type-definition-guard", {}).get("baseline", {})
    )
    modules_by_definition: defaultdict[tuple[str, str], set[str]] = defaultdict(set)
    src = CLI / "src"
    for path in sorted((src / "tbhbdev").rglob("*.py")):
        module = ".".join(path.relative_to(src).with_suffix("").parts)
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in tree.body:
            match node:
                case ast.ClassDef(bases=bases, body=body):
                    kinds = {
                        ast.unparse(base).split("[", 1)[0].rsplit(".", 1)[-1]
                        for base in bases
                    } & {"Protocol", "TypedDict"}
                    for kind in kinds:
                        text = ast.unparse(ast.Module(body=body, type_ignores=[]))
                        modules_by_definition[kind, text].add(module)
                case ast.TypeAlias(value=value):
                    modules_by_definition["alias", ast.unparse(value)].add(module)
                case ast.AnnAssign(
                    annotation=annotation, value=ast.expr() as value
                ) if ast.unparse(annotation).rsplit(".", 1)[-1] == "TypeAlias":
                    modules_by_definition["alias", ast.unparse(value)].add(module)
                # The CLI also has implicit aliases such as Runner and StoredRecord.
                case ast.Assign(
                    targets=[ast.Name(id=name)],
                    value=(
                        ast.Subscript(value=ast.Name())
                        | ast.BinOp(op=ast.BitOr(), left=ast.Name(), right=ast.Name())
                    ) as value,
                ) if name[0].isupper() and not name.isupper():
                    modules_by_definition["alias", ast.unparse(value)].add(module)

    duplicates = [
        f"{kind} {body!r} is defined in {', '.join(sorted(modules))}"
        for (kind, body), modules in sorted(modules_by_definition.items())
        if len(modules) > 1 and modules.difference(baseline.get(kind, {}).get(body, []))
    ]
    assert not duplicates, "\n".join(duplicates)


def test_baseline_rejects_copy_in_new_module(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    sources = CLI / "src/tbhbdev"
    sources.mkdir(parents=True)
    CONFIG.write_text(
        "[tool.type-definition-guard.baseline.alias]\n"
        '"dict[str, object]" = ["tbhbdev.first", "tbhbdev.second"]\n',
        encoding="utf-8",
    )
    for name in ("first", "second"):
        (sources / f"{name}.py").write_text(
            "type Data = dict[str, object]", encoding="utf-8"
        )
    test_unique_type_definitions()

    (sources / "third.py").write_text("type Copy = dict[str, object]", encoding="utf-8")
    with pytest.raises(
        AssertionError, match=r"tbhbdev\.first.*tbhbdev\.second.*tbhbdev\.third"
    ):
        test_unique_type_definitions()


def imports(node: ast.AST) -> list[tuple[str, str]]:
    """Return (qualified name, bound name) for each name an import statement binds."""
    match node:
        case ast.Import(names=names):
            return [(a.name, a.asname or a.name.split(".")[0]) for a in names]
        case ast.ImportFrom(module=str() as module, names=names):
            return [(f"{module}.{a.name}", a.asname or a.name) for a in names]
    return []


def breaches(node: ast.AST, *, inside: bool) -> list[str]:
    names = [qualified for qualified, _ in imports(node)]
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
        names.append(f"{node.value.id}.{node.attr}")
    if not inside:
        return [name for name in names if name in GUARDED_CALLS]
    foreign = any(
        name.startswith("tbhbdev.") and not name.startswith("tbhbdev.support")
        for name in names
    )
    return ["foreign-import"] if foreign else []


def support_violations(
    sources: dict[str, str], listed: set[str]
) -> list[tuple[str, str, str]]:
    """Return (kind, path, line) for each breach of the support rules."""
    found: list[tuple[str, str, str]] = []
    for path, source in sorted(sources.items()):
        inside = path.startswith("support/")
        if inside and path != "support/__init__.py" and path not in listed:
            found.append(("unlisted", path, "line 1"))
        support_names: set[str] = set()
        exported: set[str] = set()
        export_line = ""
        for node in ast.walk(ast.parse(source, filename=path)):
            if not isinstance(node, ast.stmt | ast.expr):
                continue
            where = f"line {node.lineno}"
            found.extend((kind, path, where) for kind in breaches(node, inside=inside))
            support_names.update(
                bound
                for qualified, bound in imports(node)
                if qualified.startswith("tbhbdev.support.")
            )
            match node:
                case ast.Assign(
                    targets=[ast.Name(id="__all__")], value=ast.List(elts=elts)
                ):
                    exported = {e.value for e in elts if isinstance(e, ast.Constant)}
                    export_line = where
        if not inside and support_names & exported:
            found.append(("re-export", path, export_line))
    return found


@pytest.mark.parametrize(
    ("sources", "expected"),
    [
        (
            {"agent/x.py": "import os\nos.replace(a, b)\n"},
            [("os.replace", "agent/x.py", "line 2")],
        ),
        ({"support/a.py": "import os\nos.replace(a, b)\n"}, []),
        (
            {"agent/x.py": "import fcntl\nfcntl.flock(fd, 1)\n"},
            [("fcntl.flock", "agent/x.py", "line 2")],
        ),
        (
            {"agent/x.py": "from os import replace\n"},
            [("os.replace", "agent/x.py", "line 1")],
        ),
        ({"support/a.py": "from os import replace\n"}, []),
        ({"support/new.py": ""}, [("unlisted", "support/new.py", "line 1")]),
        (
            {"support/a.py": "from tbhbdev.agent import model\n"},
            [("foreign-import", "support/a.py", "line 1")],
        ),
        (
            {"support/a.py": "import tbhbdev.agent.model\n"},
            [("foreign-import", "support/a.py", "line 1")],
        ),
        (
            {"support/a.py": "from tbhbdev import agent\n"},
            [("foreign-import", "support/a.py", "line 1")],
        ),
        (
            {
                "support/a.py": (
                    "from tbhbdev import support\n"
                    "from tbhbdev.support import b\n"
                    "import tbhbdev.support.b\n"
                )
            },
            [],
        ),
        (
            {
                "agent/x.py": (
                    "from tbhbdev.support.json import Json\n"
                    '__all__ = ["Json", "other"]\n'
                )
            },
            [("re-export", "agent/x.py", "line 2")],
        ),
        (
            {
                "agent/x.py": (
                    "from tbhbdev.support.json import Json\n"
                    "from tbhbdev.agent import other\n"
                    '__all__ = ["other"]\n'
                )
            },
            [],
        ),
    ],
)
def test_support_rules_flag_violations(
    sources: dict[str, str], expected: list[tuple[str, str, str]]
) -> None:
    assert support_violations(sources, {"support/a.py"}) == expected


def test_support_stays_generic() -> None:
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))["tool"]["support-guard"]
    sources = {
        path.relative_to(SOURCE).as_posix(): path.read_text(encoding="utf-8")
        for path in SOURCE.rglob("*.py")
    }
    found = support_violations(sources, set(config["modules"]))
    baseline: dict[str, list[str]] = config["baseline"]
    new = [
        f"{kind}: {path}: {where}"
        for kind, path, where in found
        if path not in baseline.get(kind, [])
    ]
    present = {(kind, path) for kind, path, _ in found}
    stale = [
        f"{kind}: {path} is in the baseline but no longer violates"
        for kind, paths in baseline.items()
        for path in paths
        if (kind, path) not in present
    ]
    assert not new + stale, "\n".join(new + stale)


def acronym_violations(source: str, path: str) -> list[str]:
    violations: list[str] = []
    for node in ast.walk(ast.parse(source, filename=path)):
        match node:
            case ast.ClassDef(name=name):
                pass
            case ast.TypeAlias(name=ast.Name(id=name)):
                if (path, name) in LEGACY_JSON_ALIASES:
                    continue
            case _:
                continue
        if name in GH_TYPE_NAMES:
            continue
        expected = CAPWORDS_PART.sub(
            lambda part: ACRONYMS.get(part[0].lower(), part[0]), name
        )
        if name != expected:
            violations.append(f"{path}:{node.lineno}: {name} should be {expected}")
    return violations


def test_type_names_capitalize_acronyms() -> None:
    violations = [
        violation
        for path in sorted(SOURCE.rglob("*.py"))
        for violation in acronym_violations(
            path.read_text(encoding="utf-8"), path.relative_to(SOURCE).as_posix()
        )
    ]
    assert not violations, "\n".join(violations)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("class JsonThing: pass", ["example.py:1: JsonThing should be JSONThing"]),
        ("class GhThing: pass", ["example.py:1: GhThing should be GHThing"]),
        ("class GhApiThing: pass", ["example.py:1: GhApiThing should be GHAPIThing"]),
        ("type _ClientApi = object", ["example.py:1: _ClientApi should be _ClientAPI"]),
        (
            "class Outer:\n    class OsInfo: pass",
            ["example.py:2: OsInfo should be OSInfo"],
        ),
        ("class JSONAPIClient: pass\ntype OSInfo = object", []),
        ("class GhError: pass\nclass GhApi: pass", []),
        ("class Host: pass\ndef fetchJson(): pass", []),
    ],
)
def test_acronym_spelling(source: str, expected: list[str]) -> None:
    assert acronym_violations(source, "example.py") == expected


def test_exact_gh_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        sys.modules[__name__], "GH_TYPE_NAMES", GH_TYPE_NAMES | {"GhThing"}
    )
    assert not acronym_violations("class GhThing: pass", "example.py")


def test_legacy_json_exception_applies_only_to_the_listed_alias() -> None:
    assert not acronym_violations("type Json = dict[str, object]", "support/json.py")
    assert acronym_violations("type Json = dict[str, object]", "example.py")
    assert acronym_violations("class Json: pass", "support/json.py")


def import_names(node: ast.AST) -> list[str]:
    match node:
        case ast.Import(names=aliases):
            return [alias.name for alias in aliases]
        case ast.ImportFrom(module=str() as module, names=aliases, level=0):
            return [module, *(f"{module}.{alias.name}" for alias in aliases)]
    return []


def tree_violations(tests: Path, baseline: Path) -> list[str]:
    """List the ways the test tree breaks the rule that helpers live in testing."""
    paths = sorted(tests.rglob("*.py"))
    modules = set()
    for path in paths:
        parts = path.relative_to(tests).with_suffix("").parts
        modules.update(".".join(parts[:size]) for size in range(1, len(parts) + 1))
    listed = set(baseline.read_text(encoding="utf-8").splitlines())
    violations = []
    for path in paths:
        name = path.as_posix()
        if path.name == "__init__.py":
            entry = f"{name}: has an __init__.py"
            if entry not in listed:
                violations.append(entry)
            listed.discard(entry)
        # The factory baseline still records bare imports by file.
        listed_file = name in listed
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=name)
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Import, ast.ImportFrom)):
                continue
            names = import_names(node)
            if isinstance(node, ast.ImportFrom) and node.level:
                problem = "relative import"
            elif any(n == "tests" or n.startswith("tests.") for n in names):
                problem = "imports tests."
            elif shared := modules.intersection(names):
                if listed_file:
                    listed.discard(name)
                    continue
                problem = f"imports test-tree module {', '.join(sorted(shared))}"
            else:
                continue
            statement = ast.unparse(node)
            entry = f"{name}: {statement}"
            if entry not in listed:
                violations.append(f"{name}:{node.lineno}: {problem}: {statement}")
            listed.discard(entry)
    violations.extend(
        f"{entry}: stale baseline entry, remove it" for entry in sorted(listed)
    )
    return violations


def plant_tests(
    root: Path, monkeypatch: pytest.MonkeyPatch, files: dict[str, str], listed: str = ""
) -> None:
    monkeypatch.chdir(root)
    for name, source in {"fake_tool.py": "", **files}.items():
        path = TESTS / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source, encoding="utf-8")
    TREE_IMPORT_BASELINE.write_text(listed, encoding="utf-8")


@pytest.mark.parametrize(
    "project", [CLI, OPS_PACKAGES / "tbhbops", OPS_PACKAGES / "tbhbops-cli"]
)
def test_tests_share_helpers_only_through_the_testing_package(project: Path) -> None:
    violations = tree_violations(project / "tests", project / TREE_IMPORT_BASELINE.name)
    assert not violations, "\n".join(violations)


@pytest.mark.parametrize(
    ("name", "source", "message"),
    [
        ("__init__.py", "", "has an __init__.py"),
        ("unit/__init__.py", '"""Unit."""\n', "has an __init__.py"),
        ("test_a.py", "from . import fake_tool\n", "relative import"),
        ("test_a.py", "from .fake_tool import run\n", "relative import"),
        ("test_a.py", "from tests import fake_tool\n", "imports tests."),
        ("test_a.py", "import tests.fake_tool\n", "imports tests."),
        ("test_a.py", "import fake_tool\n", "imports test-tree module fake_tool"),
        ("test_a.py", "from fake_tool import run\n", "fake_tool"),
        ("unit/test_a.py", "from unit import test_b\n", "unit.test_b"),
    ],
)
def test_planted_test_tree_import_fails(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    name: str,
    source: str,
    message: str,
) -> None:
    plant_tests(tmp_path, monkeypatch, {name: source, "unit/test_b.py": ""})
    violations = tree_violations(TESTS, TREE_IMPORT_BASELINE)
    assert any(message in violation for violation in violations), violations


def test_listed_test_tree_import_passes_until_it_goes_stale(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    listed = "factory/cli/tests/test_a.py\n"
    plant_tests(tmp_path, monkeypatch, {"test_a.py": "import fake_tool\n"}, listed)
    assert tree_violations(TESTS, TREE_IMPORT_BASELINE) == []

    (TESTS / "test_a.py").write_text("import pytest\n", encoding="utf-8")
    assert tree_violations(TESTS, TREE_IMPORT_BASELINE) == [
        "factory/cli/tests/test_a.py: stale baseline entry, remove it"
    ]

    (TESTS / "test_a.py").unlink()
    assert tree_violations(TESTS, TREE_IMPORT_BASELINE) == [
        "factory/cli/tests/test_a.py: stale baseline entry, remove it"
    ]


@pytest.mark.parametrize("project", ["tbhbops", "tbhbops-cli"])
def test_ops_test_tree_rejects_new_imports_in_listed_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, project: str
) -> None:
    monkeypatch.chdir(tmp_path)
    package = Path("ops/packages") / project
    tests = package / "tests"
    tests.mkdir(parents=True)
    (tests / "__init__.py").touch()
    (tests / "helper.py").touch()
    test = tests / "test_a.py"
    test.write_text("from .helper import old\nimport helper\n", encoding="utf-8")
    baseline = package / "test_tree_imports_baseline.txt"
    baseline.write_text(
        f"{tests}/__init__.py: has an __init__.py\n"
        f"{test}: from .helper import old\n"
        f"{test}: import helper\n",
        encoding="utf-8",
    )
    assert tree_violations(tests, baseline) == []

    test.write_text(
        "from .helper import old\nimport helper\nfrom .helper import new\n",
        encoding="utf-8",
    )
    assert tree_violations(tests, baseline) == [
        f"{test}:3: relative import: from .helper import new"
    ]


def test_testing_package_stays_out_of_mutmut_and_the_wheel() -> None:
    config = tomllib.loads(CONFIG.read_text(encoding="utf-8"))["tool"]
    assert "src/tbhbdev/testing/*" in config["mutmut"]["do_not_mutate"]
    assert "tbhbdev/testing/**" in config["uv"]["build-backend"]["wheel-exclude"]


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
