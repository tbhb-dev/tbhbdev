# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Bounded repairs for the account clone and its pinned check tools."""

from __future__ import annotations

import os
import signal
import subprocess  # nosec B404
import sys
import time
from contextlib import suppress
from pathlib import Path

from tbhbdev.alpha.install import check_tools

FETCH_SECONDS = 120
TOOLS_SECONDS = 600
REFSPEC = "+refs/heads/main:refs/remotes/origin/main"


def run_command(clone: Path, argv: list[str], seconds: float) -> tuple[int, str]:
    """Run one repair command with a deadline for its process group."""
    env = {
        **os.environ,
        "GIT_TERMINAL_PROMPT": "0",
        "PYTHONPATH": os.pathsep.join(str(Path(path).absolute()) for path in sys.path),
    }
    with subprocess.Popen(  # nosec B603
        argv,
        cwd=clone,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        text=True,
    ) as child:
        out = None
        try:
            out, _ = child.communicate(timeout=max(0, seconds))
        except subprocess.TimeoutExpired:
            raise TimeoutError from None
        finally:
            if out is None:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
    return child.returncode, (out or "").strip("\n")


def _git(clone: Path, deadline: float, *args: str) -> tuple[int, str]:
    return run_command(
        clone,
        [
            "git",
            "--no-optional-locks",
            "-c",
            "core.hooksPath=/dev/null",
            "-c",
            "submodule.recurse=false",
            *args,
        ],
        deadline - time.monotonic(),
    )


def _require_clean_main(clone: Path, deadline: float) -> None:
    if not clone.is_dir():
        message = "needs-hands: clone is missing"
        raise OSError(message)
    code, top = _git(clone, deadline, "rev-parse", "--show-toplevel")
    if code or top != str(clone.resolve()):
        message = "needs-hands: clone is not a Git worktree root"
        raise OSError(message)
    if _git(clone, deadline, "symbolic-ref", "-q", "HEAD") != (0, "refs/heads/main"):
        message = "needs-hands: main is not checked out"
        raise OSError(message)
    code, status = _git(
        clone,
        deadline,
        "status",
        "--porcelain",
        "--untracked-files=all",
        "--ignore-submodules=none",
    )
    if code or status:
        message = "needs-hands: worktree is not clean"
        raise OSError(message)


def _fetch(clone: Path, deadline: float) -> None:
    code, _ = _git(
        clone,
        deadline,
        "fetch",
        "--no-tags",
        "--no-prune",
        "--no-prune-tags",
        "--refmap=",
        "--no-auto-maintenance",
        "--no-recurse-submodules",
        "origin",
        REFSPEC,
    )
    if code:
        message = "failed: fetch-clone could not fetch origin main"
        raise OSError(message)


def refresh_clone(clone: Path) -> None:
    """Refresh the tracking ref for the first check, on a clean main only."""
    deadline = time.monotonic() + 10
    _require_clean_main(clone, deadline)
    _fetch(clone, deadline)


def fetch_clone(clone: Path) -> str:
    """Fetch origin main and fast-forward the checked-out main safely."""
    deadline = time.monotonic() + FETCH_SECONDS
    _require_clean_main(clone, deadline)
    _fetch(clone, deadline)
    _require_clean_main(clone, deadline)
    code, _ = _git(
        clone,
        deadline,
        "merge-base",
        "--is-ancestor",
        "refs/heads/main",
        "refs/remotes/origin/main",
    )
    if code:
        return "needs-hands: main cannot fast-forward to origin/main"
    code, _ = _git(
        clone,
        deadline,
        "merge",
        "--ff-only",
        "--no-autostash",
        "--no-overwrite-ignore",
        "refs/remotes/origin/main",
    )
    return "failed: fetch-clone could not fast-forward main" if code else "repaired"


def install_tools(clone: Path) -> str:
    """Run the check-tools installer in the clone under one deadline."""
    code, _ = run_command(
        clone,
        [
            sys.executable,
            "-P",
            "-c",
            (
                f"from {check_tools.__name__} import install_check_tools; "
                "raise SystemExit(install_check_tools(dry_run=False))"
            ),
        ],
        TOOLS_SECONDS,
    )
    return "failed: install-tools" if code else "repaired"
