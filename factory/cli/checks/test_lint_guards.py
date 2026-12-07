"""Check CLI import contracts, type names, and duplicate type definitions."""

import ast
import os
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
ACRONYMS = {name.lower(): name for name in ("API", "GH", "JSON", "OS")}
CAPWORDS_PART = re.compile(r"[A-Z]+(?=[A-Z][a-z]|[^A-Za-z]|$)|[A-Z]?[a-z]+")
GH_TYPE_NAMES = {"GhApi", "GhError", "GhResult", "GhTransport"}
LEGACY_JSON_ALIASES = {
    ("agy.py", "Json"),
    ("content_model.py", "Json"),
    ("content_vet.py", "Json"),
    ("gh_app/shim.py", "Json"),
    ("install/model.py", "Json"),
    ("merge/loop_queue.py", "_Json"),
    ("secrets_connect.py", "Json"),
    ("support/hook_input.py", "Json"),
    ("support/json.py", "Json"),
}


@pytest.mark.parametrize(
    ("contract", "module", "target", "statement"),
    [
        ("cli-layers", "runner", "tbhbdev.cli", "from tbhbdev import cli"),
        (
            "cli-decisions",
            "agent.decisions.argv",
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


def _go_env(tmp_path: Path) -> dict[str, str]:
    env = dict(os.environ)
    srcdir = env.get("TEST_SRCDIR", "")
    go_bin = next(Path(srcdir).glob("rules_go++*/bin/go"), None) if srcdir else None
    if go_bin is not None:
        shared = Path(env.get("TEST_TMPDIR") or str(tmp_path))
        proxy_root = next(Path(srcdir).glob("*/go_mod_proxy.root"), None)
        env["PATH"] = f"{go_bin.parent}{os.pathsep}{env.get('PATH', '')}"
        env["GOROOT"] = str(go_bin.parent.parent)
        env["GOTOOLCHAIN"] = "local"
        env["GOCACHE"] = str(shared / "gocache")
        env["GOPATH"] = str(shared / "gopath")
        env["GOFLAGS"] = "-mod=mod"
        env["GOPROXY"] = proxy_root.parent.as_uri() if proxy_root else "off"
    return env


def _check_go_module(
    module_dir: Path, tmp_path: Path
) -> subprocess.CompletedProcess[str]:
    gometrics = shutil.which("gometrics")
    design_report = shutil.which("design_report")
    assert gometrics is not None
    assert design_report is not None

    measured = subprocess.run(
        [gometrics, str(module_dir)],
        env=_go_env(tmp_path),
        text=True,
        capture_output=True,
        check=False,
    )
    assert measured.returncode == 0, measured.stderr
    report = tmp_path / "report.json"
    budget = tmp_path / "budget.json"
    report.write_text(measured.stdout, encoding="utf-8")
    budget.write_text("{}", encoding="utf-8")
    return subprocess.run(
        [design_report, "--check", str(budget), str(report)],
        text=True,
        capture_output=True,
        check=False,
    )


def test_cli_go_interfaces(tmp_path: Path) -> None:
    result = _check_go_module(CLI, tmp_path)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.parametrize(
    ("files", "expected_code", "expected_message"),
    [
        pytest.param(
            {
                "pkg/pkg.go": (
                    "package pkg\n"
                    "type Big interface {\n"
                    "    M1()\n    M2()\n    M3()\n    M4()\n    M5()\n    M6()\n"
                    "}\n"
                ),
            },
            1,
            "has 6 methods (limit 5)",
            id="more-than-five-methods",
        ),
        pytest.param(
            {
                "pkg/pkg.go": (
                    "package pkg\n"
                    "type Store interface { Get() string }\n"
                    "type realStore struct{}\n"
                    'func (realStore) Get() string { return "" }\n'
                ),
            },
            1,
            "has 1 concrete provider and no hand fake",
            id="single-provider-without-double",
        ),
        pytest.param(
            {
                "pkg/pkg.go": (
                    "package pkg\n"
                    "type Store interface { Get() string }\n"
                    "type realStore struct{}\n"
                    'func (realStore) Get() string { return "" }\n'
                ),
                "pkg/pkg_test.go": (
                    "package pkg\n"
                    "type fakeStore struct{}\n"
                    'func (fakeStore) Get() string { return "fake" }\n'
                ),
            },
            0,
            "",
            id="single-provider-with-hand-fake",
        ),
        pytest.param(
            {
                "pkg/pkg.go": (
                    "package pkg\n"
                    "type Store interface { Get() string }\n"
                    "type realStore struct{}\n"
                    'func (realStore) Get() string { return "" }\n'
                ),
                "pkg/mock_store_test.go": (
                    "// Code generated by moq; DO NOT EDIT.\n\n"
                    "package pkg\n"
                    "type mockStore struct{}\n"
                    'func (mockStore) Get() string { return "" }\n'
                ),
            },
            1,
            "generated fake",
            id="generated-fake-on-consumer-interface",
        ),
        pytest.param(
            {
                "pkg/pkg.go": (
                    'package pkg\nimport "io"\nfunc ReadAll(r io.Reader) {}\n'
                ),
                "pkg/mock_reader_test.go": (
                    "// Code generated by moq; DO NOT EDIT.\n\n"
                    "package pkg\n"
                    "type mockReader struct{}\n"
                    "func (mockReader) Read(p []byte) (int, error) { return 0, nil }\n"
                ),
            },
            0,
            "",
            id="generated-fake-on-third-party-interface",
        ),
        pytest.param(
            {
                "pkg/pkg.go": (
                    "package pkg\n"
                    "type Runner interface { Run() }\n"
                    "type first struct{}\n"
                    "type second struct{}\n"
                    "func (first) Run() {}\n"
                    "func (second) Run() {}\n"
                ),
            },
            0,
            "",
            id="two-providers-no-double-required",
        ),
    ],
)
def test_consumer_owned_interface_rules(
    tmp_path: Path,
    files: dict[str, str],
    expected_code: int,
    expected_message: str,
) -> None:
    mod = tmp_path / "mod"
    mod.mkdir()
    (mod / "go.mod").write_text(
        "module example.com/test\n\ngo 1.21\n", encoding="utf-8"
    )
    for rel, content in files.items():
        target = mod / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")

    result = _check_go_module(mod, tmp_path)
    assert result.returncode == expected_code, result.stdout + result.stderr
    if expected_message:
        assert expected_message in result.stderr


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
