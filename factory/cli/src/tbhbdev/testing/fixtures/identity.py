# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Isolated repositories and generic helpers for identity hook tests."""

import io
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast
lazy from collections.abc import Callable

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.identity import (
    models,
    receipts,
    records,
    storage,
)
from tbhbdev.identity.commit import policy as commit_policy
from tbhbdev.support import git as git_repo
from tbhbdev.testing.builders.identity import (
    ROOT,
    SESSION_HASH,
    document,
    make_receipt,
)
lazy from tbhbdev.support.json import JSON

SRC = Path(git_repo.__file__).parents[2]


ORIGIN = "git@github.com:tbhb-dev/example.git"


HUMAN_COMMIT_ENV = {
    f"GIT_{role}_{field}": value
    for role in ("AUTHOR", "COMMITTER")
    for field, value in (("NAME", "Human"), ("EMAIL", "h@example.invalid"))
}


AGENT_VARS = (
    "GIT_",
    "PRE_COMMIT",
    "PREK",
    "CLAUDE",
    "CODEX",
    "ANTIGRAVITY",
    "AI_AGENT",
    "TBHB_GH_",
)


def run_git(repo: Path, *args: str) -> str:
    done = subprocess.run(
        ["git", "-C", str(repo), *args],
        check=True,
        capture_output=True,
        text=True,
        env=hook_env(),
    )
    return done.stdout


def init_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    run_git(path, "config", "commit.gpgsign", "false")
    run_git(path, "remote", "add", "origin", ORIGIN)
    return path.resolve()


def stage(repo: Path, name: str, text: str | None = None) -> None:
    target = repo / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(name + "\n" if text is None else text, encoding="utf-8")
    run_git(repo, "add", "--", name)


def stdin_fixture(data_dir: Path, name: str, **overrides: object) -> JSON:
    return {**loaded(data_dir / name), **overrides}


def feed(mocker: MockerFixture, data: object) -> None:
    text = data if isinstance(data, str) else json.dumps(data)
    mocker.patch.dict(vars(sys), {"stdin": io.StringIO(text)})


def no_start[T](value: T) -> T:
    """``value`` without any ``started_at``, which is the time the test ran."""
    if isinstance(value, dict):
        items = cast("dict[str, object]", value).items()
        return cast("T", {k: v for k, v in items if k != "started_at"})
    if isinstance(value, str):
        return cast("T", re.sub(r";started_at=[^;\s]+", "", value))
    return cast("T", type(value)(map(no_start, value)))  # type: ignore[call-arg]


def add_worktree(repo: Path, tree: Path) -> Path:
    """A linked worktree of `repo` at `tree`, on a new branch named after it."""
    done = git_commit(repo, "base", HUMAN_COMMIT_ENV, "--allow-empty")
    assert done.returncode == 0, done.stderr
    run_git(repo, "worktree", "add", "-q", "-b", tree.name, str(tree))
    return tree.resolve()


def write_transcript(path: Path, *records: JSON) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


def pending(repo: Path) -> list[JSON]:
    cmds = repo / ".git" / "tbhbdev-state" / "cmds"
    return [loaded(p) for p in sorted(cmds.rglob("*.json"))]


def returning[T](value: T) -> Callable[..., T]:
    """A stand-in that ignores its arguments and returns ``value``."""

    def fake(*_args: object, **_kwargs: object) -> T:
        return value

    return fake


def receipts_of(repo: Path, root: str) -> list[JSON]:
    store = storage.Repo(
        repo, repo / ".git" / "tbhbdev-state", repo / ".git" / "tbhbdev-state"
    )
    return sorted(
        (r for _, r in receipts.load_edits(store, root)), key=lambda r: str(r["path"])
    )


def msg_file(tmp_path: Path, text: str = "subject\n\nbody\n") -> Path:
    path = tmp_path / "MSG"
    path.write_text(text, encoding="utf-8")
    return path


def commit(repo: Path, message: str = "m") -> None:
    run_git(repo, "commit", "-q", "--no-verify", "-m", message)


def edits_dir(repo: Path, root: str = ROOT) -> Path:
    return repo / ".git" / "tbhbdev-state" / "edits" / records.hx(root)


def put_receipt(repo: Path, name: str, receipt: JSON, root: str = ROOT) -> Path:
    path = edits_dir(repo, root) / name
    storage.write_json(path, receipt)
    return path


def claims_of(repo: Path) -> dict[str, JSON]:
    folder = repo / ".git" / "tbhbdev-state" / "claims"
    return {p.stem: loaded(p) for p in sorted(folder.glob("*.json"))}


NO_SESSION_MESSAGE = (
    "this commit claims the agent identity but no agent session is attached. "
    "Agents: commit from the harness's own host, where the session's hooks run. "
    "Humans: commit as yourself; the agent identity is reserved for agent sessions."
)


needs_prek = pytest.mark.skipif(
    shutil.which("prek") is None and shutil.which("mise") is None,
    reason="prek (or mise to run it) is required",
)


def hook_env(extra: dict[str, str] | None = None) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(AGENT_VARS[1:])}
    # Mutmut's marker would make the child look up mutmut's config from the
    # temp repo; the child runs the module unmutated.
    env.pop("MUTANT_UNDER_TEST", None)
    # An inherited model would stamp every child as an agent run.
    env.pop(commit_policy.RUN_MODEL_ENV, None)
    env.update(extra or {})
    return env


def record(
    repo: Path, harness: str, data: JSON, extra: dict[str, str] | None = None
) -> None:
    done = subprocess.run(
        ["tbhbdev", "identity", "record", harness],
        input=json.dumps(data),
        text=True,
        capture_output=True,
        check=False,
        cwd=repo,
        env=hook_env(extra),
    )
    assert (done.returncode, done.stderr) == (0, ""), done.stderr


def git_commit(
    repo: Path,
    message: str,
    extra: dict[str, str] | None = None,
    *flags: str,
    cwd: Path | None = None,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "commit", "-q", "-m", message, *flags],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd or repo,
        env=hook_env(extra),
    )


def last_message(repo: Path) -> str:
    return run_git(repo, "log", "-1", "--format=%B").rstrip("\n")


def trailers(repo: Path) -> list[str]:
    return [
        x
        for x in last_message(repo).splitlines()
        if x.startswith(("Generated-by", "Assisted-by"))
    ]


NOREPLY = "tbhb.dev Agent <334376894+tbhb-agent@users.noreply.github.com>"


def generated_subagents(repo: Path) -> list[str | None]:
    """The ``subagent=`` of each Generated-by trailer on HEAD (None: the root)."""
    return [
        (m[1] if (m := re.search(r"subagent=(\S+?)(;|$)", line)) else None)
        for line in trailers(repo)
        if line.startswith("Generated-by")
    ]


def edit_by(who: models.Ident, path: str, ts: float, repo: Path | None = None) -> None:
    info = storage.repo_info(repo)
    assert info is not None
    name = f"{path.replace('/', '_')}-{who.root[-4:]}-{who.subagent}-{ts}.json"
    receipt = make_receipt(path, who, None, ts)
    storage.write_json(info.state / "edits" / records.hx(who.root) / name, receipt)


def stage_doc(repo: Path, rel: str, text: str | bytes | None = None) -> None:
    target = repo / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    content = document() if text is None else text
    if isinstance(content, str):
        target.write_text(content, encoding="utf-8", newline="")
    else:
        target.write_bytes(content)
    run_git(repo, "add", "--", rel)


def staged_text(repo: Path, rel: str) -> bytes:
    return subprocess.run(
        ["git", "-C", str(repo), "show", f":{rel}"],
        check=True,
        capture_output=True,
        env=hook_env(),
    ).stdout


def session_file(store: Path) -> Path:
    return store / "sessions" / f"{records.hx(SESSION_HASH)}.json"


NOW = 1_794_614_400.0


def loaded(path: Path) -> JSON:
    return cast("JSON", json.loads(path.read_text(encoding="utf-8")))


def observe_git(
    mocker: MockerFixture,
) -> list[tuple[tuple[str, ...], Path | None]]:
    """Collect Git calls while allowing them to run."""
    calls: list[tuple[tuple[str, ...], Path | None]] = []
    real = git_repo.git

    def spy(*args: str, cwd: Path | None = None) -> tuple[int, str]:
        calls.append((args, cwd))
        return real(*args, cwd=cwd)

    mocker.patch.object(git_repo, "git", autospec=True, side_effect=spy)
    return calls


def spy_dirs(mocker: MockerFixture) -> list[Path]:
    """Record every directory that is globbed or listed."""
    seen: list[Path] = []
    for name in ("glob", "iterdir"):
        real: Callable[..., object] = getattr(Path, name)
        spy = mocker.spy(Path, name)

        def wrap(
            self: Path,
            *args: object,
            _real: Callable[..., object] = real,
            **kwargs: object,
        ) -> object:
            seen.append(self)
            return _real(self, *args, **kwargs)

        spy.side_effect = wrap
    return seen
