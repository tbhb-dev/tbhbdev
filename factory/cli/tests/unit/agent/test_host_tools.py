"""Host paths and script interpreters are resolved before execution."""

import dataclasses
import re
from pathlib import Path

import pytest

from tbhbdev.agent import host_tools
from tbhbdev.agent.model import OS, Invalid
from tbhbdev.support import host_tools as support_host_tools
from tbhbdev.testing.builders.agent import settings
from tbhbdev.testing.fixtures.fake_tool import write_fake


def report_versions(monkeypatch: pytest.MonkeyPatch, reports: dict[Path, str]) -> None:
    """Answer version probes from a table instead of running the tools."""

    def reported(path: str, **_kwargs: object) -> str:
        return reports.get(Path(path), "")

    monkeypatch.setattr(host_tools.tool_pins, "reported_version", reported)


@pytest.mark.parametrize("os", OS)
def test_host_path_is_fixed_and_scoped(
    os: OS, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    original = settings()
    configured = dataclasses.replace(
        original,
        sandbox=dataclasses.replace(original.sandbox, host_path=("/example/bin",)),
    )
    monkeypatch.setenv("PATH", "/untrusted")
    entries = ("/usr/bin", "/bin", "/usr/sbin", "/sbin")
    if os is OS.MACOS:
        entries += ("/opt/homebrew/bin", "/usr/local/bin")
    assert host_tools.search_path(configured, os) == (*entries, "/example/bin")
    directories = ":".join((*entries, "/example/bin"))
    executable = tmp_path / "git"
    write_fake(executable, "")

    def which(name: str, *, path: str) -> str | None:
        assert path == directories
        return str(executable) if name == "git" else None

    monkeypatch.setattr(support_host_tools.shutil, "which", which)
    before = support_host_tools.search()
    with host_tools.configured(configured, os):
        assert support_host_tools.search() == directories
        assert support_host_tools.resolve("git") == str(executable.resolve())
        with pytest.raises(Invalid) as caught:
            support_host_tools.resolve("missing")
        assert str(caught.value) == (
            f"host executable missing was not found on PATH {directories}"
        )
    assert support_host_tools.search() == before


def test_account_tool_prefers_host_search_then_falls_back_to_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    host_bin = tmp_path / "bin"
    host_bin.mkdir()
    account_bin = tmp_path / ".local/bin"
    account_bin.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path))
    host_tool = host_bin / "tool"
    write_fake(host_tool, "")
    account_tool = account_bin / "tool"
    write_fake(account_tool, "")

    with support_host_tools.host_search.set(str(host_bin)):
        assert host_tools.account_tool("tool") == str(host_tool.resolve())
        host_tool.unlink()
        assert host_tools.account_tool("tool") == str(account_tool.resolve())


def test_account_tool_falls_back_to_mise_install(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.delenv("MISE_DATA_DIR", raising=False)
    monkeypatch.delenv("XDG_DATA_HOME", raising=False)
    mise_tool = tmp_path / ".local/share/mise/installs/gitleaks/8.30.1/gitleaks"
    mise_tool.parent.mkdir(parents=True)
    write_fake(mise_tool, "")

    def empty_account_path(_home: str) -> tuple[str, ...]:
        return (str(empty),)

    monkeypatch.setattr(support_host_tools, "account_path", empty_account_path)

    with support_host_tools.host_search.set(str(empty)):
        assert host_tools.account_tool("gitleaks") == str(mise_tool.resolve())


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
    write_fake(tmp_path / "ruff", "")
    report_versions(monkeypatch, {tmp_path / "ruff": "ruff version 1.2.3"})
    with pytest.raises(Invalid, match=r"ruff missing, expected pinned version 1\.2\.3"):
        host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})


def test_target_refusal_lists_every_problem_on_one_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    (tmp_path / "mise.toml").write_text(
        '[tools]\nnode = "1.2.3"\nvale = "2.3.4"\ngo = "3.4.5"\n'
    )
    write_fake(tmp_path / "vale", "")
    reports = {tmp_path / "vale": "vale version 2.3.3"}
    report_versions(monkeypatch, reports)
    message = (
        "pinned check tools: node missing, expected pinned version 1.2.3, "
        "vale reports 2.3.3, expected pinned version 2.3.4. "
        "Run `tbhbdev install` from a checkout at the run's starting ref."
    )
    with pytest.raises(Invalid, match=f"^{re.escape(message)}$"):
        host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})
    for name, version in (("node", "1.2.3"), ("vale", "2.3.4")):
        executable = tmp_path / "mise/installs" / name / version / name
        executable.parent.mkdir(parents=True)
        write_fake(executable, "")
        reports[executable] = f"{name} version {version}"
    host_tools.require_check_tools(tmp_path, {"PATH": str(tmp_path)})
