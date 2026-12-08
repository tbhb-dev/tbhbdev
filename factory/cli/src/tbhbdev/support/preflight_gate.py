# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Read the preflight result for a commit and log the push decision."""

import os
import subprocess  # nosec B404
import sys
from contextlib import suppress
from pathlib import Path

from tbhbdev.support.files import append_text
from tbhbdev.support.git import git
from tbhbdev.support.preflight_policy import REFUSE, REQUIRED_STAGES

RUN_LOG_ENV = "TBHBDEV_RUN_LOG"
PREFLIGHT = "lib/rules/lint/preflight/preflight.py"
BASE = "origin/main"
RERUN = "; CI is the full check"


def _header(sha: str) -> str | None:
    """The stage record header preflight writes for this commit, if resolvable."""
    code, tip = git("rev-parse", "--verify", "--end-of-options", f"{BASE}^{{commit}}")
    if code or not tip:
        return None
    code, merge_base = git("merge-base", tip, sha)
    if code or not merge_base:
        return None
    return f"base {tip} merge-base {merge_base}"


def _missing(sha: str, stages: Path) -> str:
    passed: set[str] = set()
    try:
        lines = stages.read_text(encoding="utf-8").splitlines()
    except OSError:
        lines: list[str] = []
    if lines and lines[0] == _header(sha):
        passed = {
            line.removesuffix(" PASS") for line in lines[1:] if line.endswith(" PASS")
        }
    names = " ".join(stage for stage in REQUIRED_STAGES if stage not in passed)
    return f"no preflight result for {sha}: stages without a pass: {names}{RERUN}"


def _record_problem(sha: str, tree: str, path: Path, missing: str) -> str:
    stored_tree, base, result = path.read_text(encoding="utf-8").splitlines()
    if stored_tree != f"tree {tree}":
        return f"record for {sha} names a different tree{RERUN}"
    if not base.startswith("base "):
        return missing
    if result == "result pass":
        return ""
    if result.startswith("result fail "):
        names = result.removeprefix("result fail ")
        return f"preflight failed at {sha}: {names}{RERUN}"
    return missing


def _problem(sha: str) -> str | None:
    """Return None when the commit is exempt from preflight."""
    missing = f"no preflight result for {sha}{RERUN}"
    try:
        code, location = git(
            "rev-parse", "--path-format=absolute", "--git-common-dir", f"{sha}^{{tree}}"
        )
        if code:
            return missing
        common, tree = location.rsplit("\n", 1)
        records = Path(common) / "tbhbdev-preflight"
        missing = _missing(sha, records / f"{sha}.stages")
        probe = subprocess.run(  # nosec B603 B607
            ["git", "cat-file", "-e", f"{sha}:{PREFLIGHT}"],
            capture_output=True,
            env={**os.environ, "LC_ALL": "C"},
            check=False,
        )
        if probe.returncode:
            # Git also diagnoses when the missing path exists in the worktree.
            absent = f"fatal: path '{PREFLIGHT}' ".encode()
            return None if probe.stderr.startswith(absent) else missing
        record = records / sha
        if record.exists():
            return _record_problem(sha, tree, record, missing)
        return _record_problem(sha, tree, records / f"{sha}.agent", missing)
    except OSError, ValueError:
        return missing


def problem(sha: str) -> str:
    """Explain why this commit lacks a passing preflight result, if required."""
    return _problem(sha) or ""


def report(sha: str, reason: str) -> None:
    verdict = "refused" if REFUSE else "would refuse"
    detail = f"{verdict} {sha}: {reason}" if reason else f"pass {sha}"
    line = f"push-gate: {detail}\n"
    with suppress(OSError, ValueError):
        sys.stderr.write(line)
    if path := os.environ.get(RUN_LOG_ENV):
        with suppress(OSError, ValueError):
            append_text(Path(path), line)


def check(sha: str) -> str:
    """Report the preflight result and return any reason to refuse the operation."""
    reason = _problem(sha)
    if reason is None:
        return ""
    report(sha, reason)
    return reason if REFUSE else ""
