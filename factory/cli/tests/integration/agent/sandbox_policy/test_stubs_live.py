"""Verify git status stays clean for every pinned sandbox-runtime stub path."""

import json
import os
import shutil
import subprocess
from importlib.resources import files
from pathlib import Path

import pytest

from tbhbdev.agent import push
from tbhbdev.agent.worktree import clone as worktree_clone


def _runfiles_path(env_var: str) -> Path:
    root = Path(os.environ["TEST_SRCDIR"]) / "_main"
    return (root / os.environ[env_var]).resolve()


def _probe_env() -> dict[str, str]:
    return os.environ | {"BAZEL_BINDIR": "."}


def _git(clone: Path, *args: str) -> str:
    return subprocess.check_output(
        ["git", "-C", str(clone), *args],
        text=True,
        timeout=10,
    ).strip()


def _init_clean_clone(root: Path, variant: str) -> Path:
    clone = root / variant
    clone.mkdir()
    _git(clone, "init", "--template=")
    _git(clone, "config", "user.name", "Test")
    _git(clone, "config", "user.email", "test@example.invalid")
    if variant == "claude_and_mcp":
        (clone / ".claude").mkdir()
        (clone / ".claude" / "settings.json").write_text("{}\n", encoding="utf-8")
        (clone / ".mcp.json").write_text("{}\n", encoding="utf-8")
    else:
        (clone / "README.md").write_text("clean\n", encoding="utf-8")
    _git(clone, "add", ".")
    _git(clone, "commit", "--no-gpg-sign", "-m", "init")
    return clone


def _pinned_srt_stubs(clone: Path) -> list[str]:
    output = subprocess.check_output(
        [
            str(_runfiles_path("SRT_PROBE")),
            "stubs",
            str(clone),
            str(_runfiles_path("SRT_LINUX_UTILS")),
        ],
        env=_probe_env(),
        text=True,
        timeout=30,
    )
    loaded: list[str] = json.loads(output)
    assert isinstance(loaded, list)
    assert all(isinstance(entry, str) for entry in loaded)
    return loaded


def _materialize_stubs(clone: Path, stub_paths: list[str]) -> None:
    created_dirs: set[Path] = set()
    for rel in stub_paths:
        target = clone / rel
        if target.exists() or any(parent in created_dirs for parent in target.parents):
            continue
        missing = next(
            ancestor
            for ancestor in reversed((target, *target.parents))
            if ancestor.is_relative_to(clone)
            and ancestor != clone
            and not ancestor.exists()
        )
        if missing == target:
            target.touch()
        else:
            missing.mkdir()
            created_dirs.add(missing)


def test_stub_list_matches_pinned_srt_version() -> None:
    manifest = json.loads(
        _runfiles_path("SRT_PACKAGE_JSON").read_text(encoding="utf-8")
    )
    pinned_text = (
        files("tbhbdev.agent.sandbox_policy")
        .joinpath("srt_stubs.json")
        .read_text(encoding="utf-8")
    )
    pinned = json.loads(pinned_text)
    go_pinned_text = _runfiles_path("GO_SRT_STUBS").read_text(encoding="utf-8")
    assert go_pinned_text == pinned_text
    pinned_version = pinned["srtVersion"]
    package_version = manifest["dependencies"]["@anthropic-ai/sandbox-runtime"]
    assert pinned_version == package_version


@pytest.mark.parametrize("variant", ["plain", "claude_and_mcp"])
def test_clean_clone_has_empty_status_with_pinned_srt_stubs(
    tmp_path: Path, variant: str
) -> None:
    clone = _init_clean_clone(tmp_path, variant)
    worktree_clone.prepare_git(clone)
    stub_paths = _pinned_srt_stubs(clone)
    assert ".claude/agents" in stub_paths
    assert ".claude/commands" in stub_paths
    _materialize_stubs(clone, stub_paths)
    assert _git(clone, "status", "--porcelain") == ""
    assert _git(clone, "status", "--porcelain", "-uall") == ""
    with push.publication(
        tmp_path, clone, _git(clone, "rev-parse", "HEAD")
    ) as directory:
        location = ("--git-dir", str(directory), "--work-tree", str(clone))
        flags = ("--no-optional-locks", "status", "--porcelain", "-uall")
        env = {"GIT_INDEX_FILE": str(clone / ".git/index")}
        status = push.history_git(directory, *location, *flags, extra_env=env)
    assert status == ""


@pytest.mark.parametrize("variant", ["plain", "claude_and_mcp"])
def test_live_srt_sandbox_has_empty_status_when_bwrap_available(
    tmp_path: Path, variant: str
) -> None:
    for tool in ("bwrap", "socat", "rg"):
        if shutil.which(tool) is None:
            pytest.skip(f"{tool} is unavailable on PATH")
    probe = subprocess.run(
        ["bwrap", "--unshare-user", "--ro-bind", "/", "/", "--", "true"],
        capture_output=True,
        check=False,
        timeout=10,
    )
    if probe.returncode != 0:
        pytest.skip("nested user namespaces unavailable in this test runner")
    clone = _init_clean_clone(tmp_path, variant)
    worktree_clone.prepare_git(clone)
    policy = tmp_path / "policy.json"
    policy.write_text(
        json.dumps(
            {
                "network": {
                    "allowedDomains": [],
                    "deniedDomains": [],
                    "allowAllUnixSockets": True,
                },
                "filesystem": {
                    "allowRead": [str(clone)],
                    "allowWrite": [str(clone), str(tmp_path)],
                    "denyRead": [],
                    "denyWrite": [],
                },
            }
        ),
        encoding="utf-8",
    )
    result = subprocess.run(
        [
            str(_runfiles_path("SRT_PROBE")),
            "run",
            str(clone),
            str(_runfiles_path("SRT_CLI")),
            str(policy),
            "git status --porcelain",
        ],
        env=_probe_env(),
        capture_output=True,
        text=True,
        check=False,
        timeout=30,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


def test_added_srt_stub_name_fails_clean_status_until_excluded(tmp_path: Path) -> None:
    clone = _init_clean_clone(tmp_path, "claude_and_mcp")
    worktree_clone.prepare_git(clone)
    stub_paths = _pinned_srt_stubs(clone)
    _materialize_stubs(clone, [*stub_paths, ".srt_new_stub"])
    assert _git(clone, "status", "--porcelain") == "?? .srt_new_stub"
    exclude = clone / ".git" / "info" / "exclude"
    updated = exclude.read_text(encoding="utf-8") + "/.srt_new_stub\n"
    exclude.write_text(updated, encoding="utf-8")
    assert _git(clone, "status", "--porcelain") == ""

    filtered = "".join(
        line
        for line in exclude.read_text(encoding="utf-8").splitlines(keepends=True)
        if line.strip().removeprefix("/") not in {".claude/agents", ".claude/commands"}
    )
    exclude.write_text(filtered, encoding="utf-8")
    status = _git(clone, "status", "--porcelain")
    assert "?? .claude/agents" in status
    assert "?? .claude/commands" in status
