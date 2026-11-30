"""Compare the account's check tools with the pins at the run's checkout."""

import re
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest
from fake_tool import write_fake

from tbhbdev.alpha.agent import host_tools
from tbhbdev.alpha.agent.model import Invalid
from tbhbdev.pinned_tools import pins as tool_pins

if TYPE_CHECKING:
    from pathlib import Path


@pytest.mark.parametrize(
    ("reports", "problem"),
    [
        ({}, "rumdl missing, expected pinned version 1.2.3"),
        (
            {"rumdl": "rumdl 1.2.2"},
            "rumdl reports 1.2.2, expected pinned version 1.2.3",
        ),
        (
            {"rumdl": "rumdl 1.2.4"},
            "rumdl reports 1.2.4, expected pinned version 1.2.3",
        ),
        ({"rumdl": "rumdl 1.2.3"}, ""),
    ],
)
def test_pin_comparison(reports: dict[str, str], problem: str) -> None:
    assert tool_pins.pin_problems({"rumdl": "1.2.3"}, reports) == (
        {"rumdl": problem} if problem else {}
    )


@pytest.mark.parametrize(
    ("name", "report"),
    [
        ("node", "v1.2.3"),
        ("cspell", "1.2.3"),
        ("scc", "scc version 1.2.3"),
        ("shellcheck", "ShellCheck\nversion: 1.2.3\nlicense: GNU"),
        ("buildifier", "buildifier version: 1.2.3 \nbuildifier scm revision: abc"),
        ("tombi", "tombi 1.2.3 (platform)"),
    ],
)
def test_version_formats(name: str, report: str) -> None:
    assert tool_pins.version_problem(name, "1.2.3", report) is None


@pytest.mark.parametrize("config", ['tools = ["node"]', '[tools]\nnode = "latest"'])
def test_invalid_pin_is_rejected(tmp_path: Path, config: str) -> None:
    (tmp_path / "mise.toml").write_text(config)
    with pytest.raises(Invalid, match=r"could not read the check tool pins"):
        host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})


def test_matching_account_tool_cannot_replace_an_exact_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise"))
    (tmp_path / "mise.toml").write_text('[tools]\nruff = "1.2.3"\n')
    write_fake(tmp_path / "ruff", "", version="1.2.3")
    with pytest.raises(Invalid, match=r"ruff missing, expected pinned version 1\.2\.3"):
        host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})


def test_target_refusal_lists_every_problem_on_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    (tmp_path / "mise.toml").write_text(
        '[tools]\nnode = "1.2.3"\nvale = "2.3.4"\ngo = "3.4.5"\n'
    )
    write_fake(tmp_path / "vale", "print('vale version 2.3.3')\n")
    message = (
        "pinned check tools: node missing, expected pinned version 1.2.3, "
        "vale reports 2.3.3, expected pinned version 2.3.4. "
        "Run `tbhbdev alpha install` from a checkout at the run's starting ref."
    )
    with pytest.raises(Invalid, match=f"^{re.escape(message)}$"):
        host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})
    for name, version in (("node", "1.2.3"), ("vale", "2.3.4")):
        executable = tmp_path / "mise/installs" / name / version / name
        executable.parent.mkdir(parents=True)
        write_fake(executable, "", version=version)
    host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})


def test_version_probe_handles_unusable_executable(tmp_path: Path) -> None:
    node = tmp_path / "node"
    node.write_text("#!/missing/interpreter\n")
    node.chmod(0o755)
    assert tool_pins.version_reports(
        {"node": str(node)}, {"PATH": str(tmp_path)}, tmp_path
    ) == {"node": ""}


def test_installed_tools_use_exact_versions_and_backend_directories(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    root = tmp_path / "mise/installs"
    node = root / "node/1.2.3/bin/node"
    scc = root / "aqua-boyter-scc/4.5.6/scc"
    for path in (node, scc):
        path.parent.mkdir(parents=True)
        write_fake(path, "")
    (node.parents[2] / "latest").symlink_to(node.parents[1], target_is_directory=True)
    assert tool_pins.installed_tools(
        {"node": "1.2.3", "aqua:boyter/scc": "4.5.6"}, tmp_path
    ) == {"node": str(node), "scc": str(scc)}
    assert tool_pins.installed_tools({"node": "2.0.0"}, tmp_path) == {}


@pytest.mark.parametrize(
    ("installed", "problems"),
    [
        ("1.2.3", {}),
        ("1.2.4", {"rumdl": "rumdl reports 1.2.4, expected pinned version 1.2.3"}),
        (None, {"rumdl": "rumdl missing, expected pinned version 1.2.3"}),
    ],
)
def test_installed_check_tools_ignore_the_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    installed: str | None,
    problems: dict[str, str],
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    (tmp_path / "mise.toml").write_text('[tools]\nrumdl = "1.2.3"\n')
    write_fake(tmp_path / "rumdl", "", version="1.2.3")  # on PATH, not installed
    if installed:
        executable = tmp_path / "mise/installs/rumdl/1.2.3/rumdl"
        executable.parent.mkdir(parents=True)
        write_fake(executable, "", version=installed)
    env = {"PATH": str(tmp_path)}
    assert tool_pins.installed_check_tools(tmp_path, env, tmp_path) == (
        {"rumdl": "1.2.3"},
        problems,
    )


@pytest.mark.parametrize(
    ("pin_node", "older_on_path", "problems"),
    [
        (True, False, {}),
        (True, True, {}),
        (
            False,
            True,
            {
                "node": "node missing, expected pinned version 20.0.0",
                "cspell": "cspell reports no version, expected pinned version 1.2.3",
            },
        ),
    ],
)
def test_installed_check_tools_prepend_pinned_directories_to_probe_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    pin_node: bool,
    older_on_path: bool,
    problems: dict[str, str],
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    (tmp_path / "mise.toml").write_text('[tools]\nnode = "20.0.0"\ncspell = "1.2.3"\n')
    pinned_node = tmp_path / "mise/installs/node/20.0.0/bin/node"
    if pin_node:
        pinned_node.parent.mkdir(parents=True)
        write_fake(pinned_node, "", version="20.0.0")
    cspell = tmp_path / "mise/installs/cspell/1.2.3/bin/cspell"
    cspell.parent.mkdir(parents=True)
    cspell.write_text(
        "#!/bin/sh\n"
        f'if [ "$(command -v node 2>/dev/null)" = "{pinned_node}" ]; then\n'
        '  printf "%s\\n" "1.2.3"\n'
        "fi\n"
    )
    cspell.chmod(0o755)
    account_bin = tmp_path / "account-bin"
    account_bin.mkdir()
    if older_on_path:
        write_fake(account_bin / "node", "", version="18.0.0")
    env = {"PATH": str(account_bin)}
    assert tool_pins.installed_check_tools(tmp_path, env, tmp_path) == (
        {"node": "20.0.0", "cspell": "1.2.3"},
        problems,
    )


def test_tool_command_bounds_a_hung_program() -> None:
    with pytest.raises(TimeoutError) as caught:
        tool_pins.tool_command(
            [sys.executable, "-c", "import time; time.sleep(10)"], timeout=0
        )
    assert isinstance(caught.value.__cause__, subprocess.TimeoutExpired)
