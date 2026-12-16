# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Isolate identity tests that exercise Git, hooks and harness state."""

import json
import os
import shlex
import shutil
import subprocess
import sys
from typing import ClassVar
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
import yaml

from tbhbdev.identity import records, sessions
from tbhbdev.testing.builders.identity import (
    EARLIER,
    EARLY,
    LAUNCH,
    OPUS,
    SESSION_HASH,
    SONNET,
)
from tbhbdev.testing.fixtures.fake_tool import pythonpath
from tbhbdev.testing.fixtures.identity import (
    AGENT_VARS,
    SRC,
    hook_env,
    init_repo,
    record,
    run_git,
    stage,
    stdin_fixture,
    write_transcript,
)
lazy from tbhbdev.support.json import JSON

# A prek config with only the agent-identity hook, as a tbhb-dev repository
# that stamps its docs would carry.
PREK_CONFIG = {
    "repos": [
        {
            "repo": "local",
            "hooks": [
                {
                    "id": "agent-identity-stamp-docs",
                    "name": "agent identity stamp docs",
                    "language": "system",
                    "entry": "tbhbdev identity stamp-docs",
                    "stages": ["pre-commit"],
                    "types": ["markdown"],
                    "pass_filenames": False,
                }
            ],
        }
    ]
}


def install_test_hooks(repo: Path) -> None:
    """Install the hooks in a test checkout without downloading a release."""
    install = (
        "import runpy\n"
        "from unittest.mock import patch\n"
        "with patch('tbhbdev.install.command.install_next_shim', return_value=0):\n"
        "    runpy.run_module('tbhbdev', run_name='__main__')\n"
    )
    done = subprocess.run(
        [sys.executable, "-c", install, "install"],
        capture_output=True,
        text=True,
        check=False,
        cwd=repo,
        env=hook_env({"PYTHONPATH": pythonpath(SRC)}),
    )
    assert done.returncode == 0, done.stderr


class ClaudeHarness:
    """Claude harness constants and setup helpers for identity tests."""

    HOOK_ENV: ClassVar[dict[str, str]] = {
        "CLAUDE_CODE_EXECPATH": "/x/2.1.316",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
    }
    COMMIT_ENV: ClassVar[dict[str, str]] = {
        "CLAUDE_CODE_SESSION_ID": "session-raw",
        "CLAUDE_CODE_EXECPATH": "/x/2.1.316",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
        "CLAUDE_EFFORT": "low",
    }
    E2E: ClassVar[dict[str, str]] = {
        "CLAUDE_CODE_SESSION_ID": "session-raw",
        "CLAUDE_CODE_EXECPATH": "/x/2.1.316",
        "CLAUDE_CODE_ENTRYPOINT": "cli",
    }
    AGENT = records.sha256_64("agent-raw")
    SUB_E2E = records.sha256_64("agent-raw")
    SESSION_RAW = records.sha256_64("session-raw")

    @staticmethod
    def data(
        data_dir: Path,
        repo: Path,
        name: str = "claude-pretooluse-bash-main.json",
        **kw: object,
    ) -> JSON:
        (repo / "session-raw.jsonl").write_text(
            json.dumps({"message": {"model": "claude-opus-5-5"}}) + "\n",
            encoding="utf-8",
        )
        return stdin_fixture(
            data_dir,
            name,
            cwd=str(repo),
            transcript_path=str(repo / "session-raw.jsonl"),
            **kw,
        )

    @staticmethod
    def seed(repo: Path) -> None:
        sessions.write_record(
            SESSION_HASH,
            {"version": "2.1.316", "model": "claude-opus-5-5", "effort": "high"},
            repo,
        )

    @staticmethod
    def turn(data_dir: Path, repo: Path) -> None:
        """A main-agent turn: its transcript has an opus reply, and a hook saw it."""
        (repo / "t.jsonl").write_text(
            json.dumps({"message": {"model": "claude-opus-5-5"}}) + "\n",
            encoding="utf-8",
        )
        data = stdin_fixture(
            data_dir,
            "claude-pretooluse-bash-main.json",
            cwd=str(repo),
            transcript_path=str(repo / "t.jsonl"),
        )
        record(repo, "claude", data, ClaudeHarness.E2E)

    @staticmethod
    def write(
        data_dir: Path, repo: Path, name: str, content: str | None = None, **kw: object
    ) -> None:
        (repo / "t.jsonl").write_text(
            json.dumps({"message": {"model": "claude-opus-5-5"}}) + "\n",
            encoding="utf-8",
        )
        if "agent_id" in kw:
            write_transcript(
                repo / "t" / "subagents" / f"agent-{kw['agent_id']}.jsonl",
                {"message": {"model": "claude-haiku-5-5"}},
            )
        data = stdin_fixture(
            data_dir,
            "claude-posttooluse-write.json",
            cwd=str(repo),
            transcript_path=str(repo / "t.jsonl"),
            tool_input={"file_path": name},
            **kw,
        )
        (repo / name).write_text(
            f"{name}\n" if content is None else content, encoding="utf-8"
        )
        record(repo, "claude", data, ClaudeHarness.E2E)

    @staticmethod
    def switch_data(data_dir: Path, repo: Path, to_model: object = SONNET) -> JSON:
        return ClaudeHarness.data(
            data_dir,
            repo,
            hook_event_name="PostModelSwitch",
            tool_name=None,
            tool_input=None,
            from_model=OPUS,
            to_model=to_model,
        )

    @staticmethod
    def reply(model: str, timestamp: str | None = EARLIER) -> JSON:
        entry: JSON = {"type": "assistant", "message": {"model": model}}
        if timestamp is not None:
            entry["timestamp"] = timestamp
        return entry


class CodexHarness:
    """Codex harness constants and setup helpers for identity tests."""

    ROOT_THREAD = "01a19ebf-adec-7210-8ba8-550921c2b924"
    CHILD_THREAD = "01a19ebf-e15a-7612-a93f-033e919906de"

    @staticmethod
    def write_rollout(home: Path, thread: str, lines: list[object]) -> Path:
        folder = home / "sessions" / "2026" / "11" / "02"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"rollout-2026-11-02T19-12-17-{thread}.jsonl"
        text = ""
        for line in lines:
            text += (line if isinstance(line, str) else json.dumps(line)) + "\n"
        path.write_text(text, encoding="utf-8")
        return path

    @staticmethod
    def turn(model: str | None, effort: str | None) -> JSON:
        return {"type": "turn_context", "payload": {"model": model, "effort": effort}}

    @staticmethod
    def meta(**payload: object) -> JSON:
        return {"type": "session_meta", "payload": payload}

    @staticmethod
    def child_meta(cwd: Path, **payload: object) -> JSON:
        """Metadata for a Codex child thread belonging to the example root."""
        return CodexHarness.meta(
            id=CodexHarness.CHILD_THREAD,
            session_id=CodexHarness.ROOT_THREAD,
            cwd=str(cwd),
            source={"subagent": 1},
            **payload,
        )

    @staticmethod
    def hook_data(
        data_dir: Path, name: str, repo: Path, rollout: Path | None, **kw: object
    ) -> JSON:
        data = stdin_fixture(data_dir, name, cwd=str(repo), **kw)
        if rollout:
            data["transcript_path"] = str(rollout)
        return data

    @staticmethod
    def hook_rollouts(home: Path, repo: Path) -> tuple[Path, Path]:
        """(root rollout, child rollout) shaped like Codex 0.166.0's."""
        root = CodexHarness.write_rollout(
            home,
            CodexHarness.ROOT_THREAD,
            [
                CodexHarness.meta(
                    id=CodexHarness.ROOT_THREAD,
                    session_id=CodexHarness.ROOT_THREAD,
                    cwd=str(repo),
                    source="exec",
                    cli_version="0.166.0",
                ),
                CodexHarness.turn("gpt-5.6-sol", "high"),
            ],
        )
        child = CodexHarness.write_rollout(
            home,
            CodexHarness.CHILD_THREAD,
            [
                CodexHarness.child_meta(repo, cli_version="0.166.0"),
                CodexHarness.turn("gpt-5.6-terra", "low"),
            ],
        )
        return root, child


@pytest.fixture(scope="session")
def claude() -> ClaudeHarness:
    return ClaudeHarness()


@pytest.fixture(scope="session")
def codex() -> CodexHarness:
    return CodexHarness()


@pytest.fixture(scope="session")
def install_hooks() -> Callable[[Path], None]:
    return install_test_hooks


@pytest.fixture(scope="session")
def fake_bin(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A `tbhbdev` on PATH that runs this source tree, as the hooks expect."""
    path = tmp_path_factory.mktemp("bin")
    tool = path / "tbhbdev"
    tool.write_text(
        "#!/bin/sh\n"
        f"PYTHONPATH={shlex.quote(pythonpath(SRC))} "
        f'exec {shlex.quote(sys.executable)} -m tbhbdev "$@"\n',
        encoding="utf-8",
    )
    tool.chmod(0o755)
    return path


@pytest.fixture
def isolated(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_bin: Path) -> Path:
    """No injected GIT_* or agent variables, no user git config, a temp HOME."""
    # One statement, not a loop: under Bazel's clean environment there is
    # nothing to remove, and a loop body that never runs is a missed branch.
    list(map(monkeypatch.delenv, [n for n in os.environ if n.startswith(AGENT_VARS)]))
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    # A hook with no cwd reads and writes the cwd's repository: keep it out of ours.
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GIT_CEILING_DIRECTORIES", str(tmp_path))
    # The agent identity, which commit-msg requires of a commit in a harness.
    for who in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{who}_NAME", "tbhb.dev Agent")
        monkeypatch.setenv(f"GIT_{who}_EMAIL", "agent@tonyburns.net")
    return tmp_path


@pytest.fixture
def repo(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = init_repo(isolated / "repo")
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def plain_checkout(isolated: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A directory outside any repository, as the working directory."""
    path = isolated / "plain"
    path.mkdir()
    monkeypatch.chdir(path)
    return path


@pytest.fixture(scope="session")
def wired_seed(tmp_path_factory: pytest.TempPathFactory, fake_bin: Path) -> Path:
    """A tbhb-dev repository with `tbhbdev install`'s git hooks, built once."""
    base = tmp_path_factory.mktemp("wired-seed")
    (base / "home").mkdir()
    with pytest.MonkeyPatch.context() as patch:
        # The install writes the user's shims and harness configs, and prek its
        # cache, under HOME: they belong to the seed, not to the cases.
        patch.setenv("HOME", str(base / "home"))
        patch.setenv("XDG_CONFIG_HOME", str(base / "xdg"))
        patch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
        patch.setenv("GIT_CEILING_DIRECTORIES", str(base))
        for who in ("AUTHOR", "COMMITTER"):
            patch.setenv(f"GIT_{who}_NAME", "tbhb.dev Agent")
            patch.setenv(f"GIT_{who}_EMAIL", "agent@tonyburns.net")
        path = init_repo(base / "wired")
        (path / ".pre-commit-config.yaml").write_text(
            yaml.safe_dump(PREK_CONFIG), encoding="utf-8"
        )
        stage(path, "base.txt")
        run_git(path, "add", ".pre-commit-config.yaml")
        run_git(path, "commit", "-q", "-m", "init")
        install_test_hooks(path)
    # A case copies this tree to another path: the hooks must stay executable,
    # and nothing the install wrote may name the seed.
    hooks = [p for p in (path / ".git" / "hooks").iterdir() if p.suffix != ".sample"]
    assert hooks
    assert all(os.access(p, os.X_OK) for p in hooks), hooks
    seed = str(base).encode()
    files = [p for p in (path / ".git").rglob("*") if p.is_file()]
    named = [p for p in files if seed in p.read_bytes()]
    assert not named, named
    return path


@pytest.fixture
def wired(isolated: Path, monkeypatch: pytest.MonkeyPatch, wired_seed: Path) -> Path:
    """A copy of the seed repository, with its git hooks, in the case's directory."""
    path = isolated / "wired"
    shutil.copytree(wired_seed, path, symlinks=True)
    monkeypatch.chdir(path)
    return path


@pytest.fixture
def launch_file(repo: Path) -> Path:
    """The launch file a launcher writes before its harness starts."""
    path = repo / ".git" / "tbhbdev-state" / "launch.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"run": LAUNCH, "started_at": EARLY}))
    return path


@pytest.fixture(autouse=True)
def isolate_hook_tests(request: pytest.FixtureRequest) -> None:
    """Give I/O tests a temporary checkout and state directory."""
    if request.path.name.endswith("_io.py"):
        request.getfixturevalue("isolated")
