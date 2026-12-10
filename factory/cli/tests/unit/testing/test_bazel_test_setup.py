"""The default CLI test target blocks I/O and keeps its home in tmp_path."""

# gazelle:include_pytest_conftest false

import ast
import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

if "TEST_TMPDIR" not in os.environ:
    pytest.skip("requires the guarded Bazel target", allow_module_level=True)


def assert_subprocess_blocked() -> None:
    with pytest.raises(
        RuntimeError, match=r"CLI unit tests.*subprocess\.Popen\.__init__"
    ):
        subprocess.run([sys.executable, "-c", "pass"], check=True)


assert_subprocess_blocked()
IMPORT_HOME = Path.home()


@pytest.fixture(scope="session")
def session_home() -> Path:
    assert_subprocess_blocked()
    return Path.home()


@pytest.fixture(scope="module")
def module_home() -> Path:
    assert_subprocess_blocked()
    return Path.home()


def test_redirects_home_before_function_setup(
    session_home: Path, module_home: Path
) -> None:
    assert IMPORT_HOME.is_relative_to(os.environ["TEST_TMPDIR"])
    assert session_home == module_home == IMPORT_HOME


def test_blocks_connect() -> None:
    with (
        socket.socket() as client,
        pytest.raises(RuntimeError, match=r"CLI unit tests.*socket\.socket\.connect"),
    ):
        client.connect(("127.0.0.1", 0))


def test_blocks_subprocess() -> None:
    assert_subprocess_blocked()


def test_blocks_sleep() -> None:
    with pytest.raises(RuntimeError, match=r"CLI unit tests.*time\.sleep"):
        time.sleep(0)


@pytest.mark.parametrize(
    "name", [name for name in dir(os) if name.startswith("exec") or name == "system"]
)
def test_blocks_os_calls(name: str) -> None:
    with pytest.raises(RuntimeError, match=rf"CLI unit tests.*os\.{name} is blocked"):
        getattr(os, name)()


@pytest.mark.skipif(not hasattr(os, "fork"), reason="requires os.fork")
def test_blocks_fork() -> None:
    def fork_and_wait() -> None:
        pid = os.fork()
        if pid == 0:
            os._exit(0)
        os.waitpid(pid, 0)

    with pytest.raises(RuntimeError, match=r"CLI unit tests.*os\.fork"):
        fork_and_wait()


def test_redirects_home_and_xdg(tmp_path: Path) -> None:
    assert Path.home() == tmp_path
    variables = (
        *(f"XDG_{kind}_HOME" for kind in ("CACHE", "CONFIG", "DATA", "STATE")),
        "XDG_CONFIG_DIRS",
        "XDG_DATA_DIRS",
        "XDG_RUNTIME_DIR",
    )
    for variable in variables:
        assert Path(os.environ[variable]) == tmp_path / variable.lower(), variable


def io_tagged_targets(
    packages: list[str], root: Path = Path(__file__).parents[2]
) -> list[str]:
    test_package = "factory/cli/tests"
    names: list[str] = []
    for package in [test_package, *packages]:
        build = root / Path(package).relative_to(test_package) / "BUILD.bazel"
        assert build.is_file(), f"Missing CLI test BUILD file: //{package}:BUILD.bazel"
        for node in ast.walk(ast.parse(build.read_text(encoding="utf-8"))):
            if not (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "cli_py_test"
            ):
                continue
            arguments = {kw.arg: kw.value for kw in node.keywords}
            if "io" in ast.literal_eval(arguments.get("tags", ast.List(elts=[]))):
                names.append(f"//{package}:{ast.literal_eval(arguments['name'])}")
    return names


def assert_io_baseline(names: list[str], baseline: Path) -> None:
    added = set(names).difference(baseline.read_text(encoding="utf-8").split())
    assert not added, f"New CLI test I/O exceptions: {sorted(added)}"


def test_io_baseline_can_only_shrink() -> None:
    names = io_tagged_targets(os.environ["IO_PACKAGES"].split())
    assert_io_baseline(names, Path(__file__).parents[2] / "io_test_baseline.txt")


@pytest.fixture
def nested_io_build(tmp_path: Path) -> Path:
    (tmp_path / "BUILD.bazel").write_text("", encoding="utf-8")
    (tmp_path / "io_test_baseline.txt").write_text("", encoding="utf-8")
    build = tmp_path / "unit" / "nested" / "BUILD.bazel"
    build.parent.mkdir(parents=True)
    return build


def test_io_baseline_allows_package_without_io_tags(
    tmp_path: Path, nested_io_build: Path
) -> None:
    nested_io_build.write_text('cli_py_test(name = "test_example")\n', encoding="utf-8")
    names = io_tagged_targets(["factory/cli/tests/unit/nested"], root=tmp_path)
    assert names == []
    assert_io_baseline(names, tmp_path / "io_test_baseline.txt")


def test_io_baseline_rejects_new_nested_io_target(
    tmp_path: Path, nested_io_build: Path
) -> None:
    nested_io_build.write_text(
        'cli_py_test(name = "test_example", tags = ["io"])\n', encoding="utf-8"
    )
    package = "factory/cli/tests/unit/nested"
    names = io_tagged_targets([package], root=tmp_path)
    assert names == [f"//{package}:test_example"]
    with pytest.raises(AssertionError, match="New CLI test I/O exceptions"):
        assert_io_baseline(names, tmp_path / "io_test_baseline.txt")


def test_io_baseline_reports_missing_package_build(
    tmp_path: Path, nested_io_build: Path
) -> None:
    package = "factory/cli/tests/unit/nested"
    assert not nested_io_build.exists()
    with pytest.raises(AssertionError, match=rf"//{package}:BUILD\.bazel"):
        io_tagged_targets([package], root=tmp_path)
