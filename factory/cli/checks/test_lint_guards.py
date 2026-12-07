"""Check CLI import contracts and type names."""

import ast
import re
import shutil
import subprocess
import sys
import tomllib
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
    ("repo/location.py", "Json"),
    ("secrets_connect.py", "Json"),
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


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
