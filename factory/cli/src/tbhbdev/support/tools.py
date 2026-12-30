# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Resolve tools and run commands in the worktree."""

import shutil
import subprocess  # nosec B404
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from types import MappingProxyType
from typing import TYPE_CHECKING

from tbhbdev.support import gh_command
from tbhbdev.support.git import git as repo_git
from tbhbdev.support.github import refresh as github_refresh
from tbhbdev.support.resolve import resolve

if TYPE_CHECKING:
    from collections.abc import Collection, Generator, Mapping, Sequence


BAZEL_ENV = ".bazel_env"
GH = gh_command.GH
GIT = "git"
COG = "cog"
MISE = "mise"
# Tools that stay on PATH; every other tool runs at its pin from the resolver.
PATH_TOOLS = frozenset({GH, GIT})


_TOOL_PATHS: ContextVar[Mapping[tuple[str, bool], str]] = ContextVar(
    "_TOOL_PATHS", default=MappingProxyType({})
)


def git(*args: str, cwd: Path | None = None) -> tuple[int, str]:
    """Run Git with the executable resolved during command startup, if any."""
    return repo_git(*args, cwd=cwd, executable=git_executable())


def root(cwd: Path | None = None) -> Path:
    """The top of the worktree containing ``cwd`` (default: the current one).

    Outside a worktree, the directory itself.
    """
    code, out = git("rev-parse", "--show-toplevel", cwd=cwd)
    return Path(out) if code == 0 else (cwd or Path.cwd())


def find_tool(name: str, *, unwrapped: bool = False, cwd: Path | None = None) -> str:
    """Find a tool: gh and git on PATH or through mise, the rest at their pin.

    ``unwrapped`` selects the raw shim. The gitleaks text scan writes its own
    config with ``[extend]``, which the rules wrapper refuses.
    """
    return _TOOL_PATHS.get().get((name, unwrapped)) or _locate(
        name, cwd or root(), unwrapped=unwrapped
    )


def _locate(name: str, top: Path, *, unwrapped: bool) -> str:
    if name not in PATH_TOOLS:
        return resolve(name, top, unwrapped=unwrapped)
    if shim := shutil.which(str(top / BAZEL_ENV / "bin" / name)):
        return shim
    if found := shutil.which(name):
        return found
    if mise := shutil.which(MISE):
        done = run([mise, "which", name])
        if done.returncode == 0 and done.stdout.strip():
            return done.stdout.strip()
    message = (
        f"{name} not found in .bazel_env, on PATH or through `mise which`; "
        "run `bazelisk run //:bazel_env` or `mise install`"
    )
    raise SystemExit(message)


def find_tools(
    names: Sequence[str], *, unwrapped: Collection[str] = ()
) -> dict[str, str]:
    """Locate each tool; the first one that cannot be found stops the command."""
    top = root()
    return {name: _locate(name, top, unwrapped=name in unwrapped) for name in names}


def _gh_result[T: (str, bytes)](
    argv: Sequence[str], stdin: T, cwd: Path | None = None
) -> subprocess.CompletedProcess[T]:
    try:
        github_refresh.refresh_if_served()
    except github_refresh.RefreshError as exc:
        raise SystemExit(str(exc)) from None
    try:
        return gh_command.run(argv, stdin=stdin, cwd=cwd)
    except gh_command.GHCommandError as exc:
        return subprocess.CompletedProcess(
            exc.cmd, exc.returncode, exc.stdout, exc.stderr
        )


def gh(argv: Sequence[str]) -> subprocess.CompletedProcess[str]:
    """Run the resolved gh and return the result for CLI diagnostics."""
    return run([find_tool(GH), *argv])


def actions_variable(repo: str, name: str) -> tuple[str, str]:
    """The GitHub Actions variable NAME of REPO, or why it can't be read."""
    try:
        done = gh(["variable", "get", name, "--repo", repo])
    except SystemExit as exc:
        return "", str(exc)
    if done.returncode != 0:
        return "", " ".join(done.stderr.split()) or f"gh exited {done.returncode}"
    return done.stdout.removesuffix("\n"), ""


def run(
    argv: Sequence[str], *, cwd: Path | None = None, stdin: str = ""
) -> subprocess.CompletedProcess[str]:
    """Run a command with captured output.

    Stdin is a pipe, never a terminal, so gh cannot prompt, and a prompt could
    push a branch.
    """
    if argv and Path(argv[0]).name == GH:
        return _gh_result(argv, stdin, cwd)
    # Argv comes from fixed names and validated draft fields.
    return subprocess.run(  # nosec B603
        list(argv),
        capture_output=True,
        text=True,
        check=False,  # pragma: no mutate -- the default, spelled for the linter
        cwd=cwd,
        input=stdin,
    )


def run_bytes(argv: Sequence[str]) -> subprocess.CompletedProcess[bytes]:
    """Run a command and keep its output as bytes, so line endings stay as written."""
    return _gh_result(argv, b"")


def git_executable() -> str:
    """Use the Git binary resolved for this command, or the default."""
    return _TOOL_PATHS.get().get((GIT, False), GIT)


@contextmanager
def resolved_tools(
    names: Sequence[str], *, unwrapped: Collection[str]
) -> Generator[None]:
    """Resolve and cache the tools for the duration of one command."""
    paths = find_tools(names, unwrapped=unwrapped)
    token = _TOOL_PATHS.set({(name, name in unwrapped): p for name, p in paths.items()})
    try:
        yield
    finally:
        _TOOL_PATHS.reset(token)
