# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Stub executables for tests that isolate host tools on PATH."""

import shlex
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import secrets
from tbhbdev.support import host_tools
from tbhbdev.testing.files import read_jsonl
lazy from tbhbdev.support.json import Json

STUBTOOL = Path(__file__).resolve().parent / "stubtool.py"
# `gh` has no emulation handler; it is installed so guard tests verify nothing runs it.
STUB_TOOLS = (
    "gh",
    "id",
    "security",
)


@dataclass
class Stubs:
    """The stub executables' directory and call log."""

    dir: Path
    bin: Path

    def calls(self, tool: str | None = None) -> list[Json]:
        entries = read_jsonl(self.dir / "calls.jsonl")
        return [e for e in entries if tool is None or e["tool"] == tool]

    def argvs(self, tool: str) -> list[list[str]]:
        return [cast("list[str]", e["argv"]) for e in self.calls(tool)]


def write_stub(launcher: Path, tool: str) -> None:
    """Write an executable that runs stubtool.main(tool, argv) under -I.

    The launcher is a /bin/sh script that execs the interpreter, because
    Linux refuses a script whose first line passes 256 bytes, and a
    `#!{sys.executable}` line does in a deep sandbox.
    """
    code = (
        "import sys\n"
        f"sys.path.insert(0, {str(STUBTOOL.parents[3])!r})\n"
        "from tbhbdev.testing.fixtures import stubtool\n"
        f"stubtool.main({tool!r}, sys.argv[1:])\n"
    )
    launcher.write_text(
        "#!/bin/sh\n"
        f'exec {shlex.quote(sys.executable)} -I -c {shlex.quote(code)} "$@"\n'
    )
    launcher.chmod(0o755)


@pytest.fixture
def stubs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> Stubs:
    """Stub tools alone on PATH, HOME in tmp_path, and no token override."""
    stub_dir = tmp_path / "stub"
    bin_dir = stub_dir / "bin"
    bin_dir.mkdir(parents=True)
    for tool in STUB_TOOLS:
        write_stub(bin_dir / tool, tool)
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("PATH", str(bin_dir))
    mocker.patch.object(host_tools, "search", autospec=True, return_value=str(bin_dir))
    monkeypatch.setenv("HOME", str(home))
    monkeypatch.setenv("STUB_DIR", str(stub_dir))
    monkeypatch.delenv(secrets.TEST_TOKEN_ENV, raising=False)
    return Stubs(stub_dir, bin_dir)
