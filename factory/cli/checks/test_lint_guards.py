"""Check CLI import contracts and duplicate type definitions."""

import ast
import shutil
import subprocess
import sys
import tomllib
from collections import defaultdict
from pathlib import Path

import pytest

CLI = Path("factory/cli")
CONFIG = CLI / "pyproject.toml"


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
    path = CLI / "src/tbhbdev" / (module.replace(".", "/") + ".py")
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
        for path in (CLI / "src/tbhbdev").iterdir()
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


if __name__ == "__main__":
    sys.exit(pytest.main([__file__]))
