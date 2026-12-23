"""Run the lockfile audit over made-up audit results."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

# Found here, not imported from tbhbdev, which would add to its test reach.
WORKSPACE = next(
    p.parent for p in Path(__file__).resolve().parents if p.name == "factory"
)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]
LOCK = "web/package-lock.json"
# Stands in for npm: the report is the audit.json next to the lockfile, so the
# base and the head each carry their own.
FAKE_NPM = """#!/bin/sh
for dir; do :; done
cat "$dir/audit.json"
grep -q url "$dir/audit.json" && exit 1
exit 0
"""


def report(*advisories: str) -> str:
    via = [
        {"url": f"https://github.com/advisories/{a}", "name": "pkg"} for a in advisories
    ]
    return json.dumps({"vulnerabilities": {"pkg": {"via": via}}})


def commit(repo: Path, lock: str, audit: str) -> None:
    (repo / LOCK).parent.mkdir(exist_ok=True)
    (repo / LOCK).write_text(lock)
    (repo / LOCK).with_name("audit.json").write_text(audit)
    subprocess.run([*GIT, "add", "web"], cwd=repo, check=True)
    subprocess.run(
        [*GIT, "commit", "--quiet", "--allow-empty", "-m", "c"], cwd=repo, check=True
    )


def run_audit(
    tmp_path: Path,
    base: tuple[str, str],
    head: tuple[str, str],
    *args: str,
    until: str = "9999-01-01",
) -> subprocess.CompletedProcess[str]:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run([*GIT, "init", "--quiet"], cwd=repo, check=True)
    commit(repo, *base)
    commit(repo, *head)
    npm = tmp_path / "bin/npm"
    npm.parent.mkdir()
    npm.write_text(FAKE_NPM)
    npm.chmod(0o755)
    ignores = tmp_path / "ignores.toml"
    ignores.write_text(
        f'[[ignore]]\nid = "GHSA-ignored"\nlock = "{LOCK}"\nuntil = {until}\n'
    )
    return subprocess.run(
        [
            sys.executable,
            "-I",
            str(WORKSPACE / ".github/actions/web-audit/audit.py"),
            f"--ignores={ignores}",
            *args,
        ],
        cwd=repo,
        env={**os.environ, "PATH": f"{npm.parent}:{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("base", "head", "code", "line"),
    [
        pytest.param(
            ("1", report()),
            ("2", report("GHSA-new")),
            1,
            f"failed: {LOCK}: GHSA-new in pkg",
            id="new-in-changed-lock",
        ),
        pytest.param(
            ("1", report("GHSA-old")),
            ("2", report("GHSA-old")),
            0,
            f"not from this change: {LOCK}: GHSA-old in pkg",
            id="old-in-changed-lock",
        ),
        pytest.param(
            ("1", report()),
            ("1", report("GHSA-new")),
            0,
            f"not from this change: {LOCK}: GHSA-new in pkg",
            id="new-in-unchanged-lock",
        ),
        pytest.param(
            ("1", "not a report"),
            ("2", report("GHSA-old")),
            1,
            f"failed: {LOCK}: GHSA-old in pkg",
            id="unreadable-base",
        ),
        pytest.param(
            ("1", report()),
            ("1", '{"error": "offline"}'),
            1,
            f"failed: {LOCK}: the audit failed",
            id="failed-audit",
        ),
    ],
)
def test_pull_request_fails_only_for_what_it_brings_in(
    tmp_path: Path,
    base: tuple[str, str],
    head: tuple[str, str],
    code: int,
    line: str,
) -> None:
    result = run_audit(tmp_path, base, head, "--base=HEAD^")
    assert result.returncode == code, result.stdout + result.stderr
    assert line in result.stdout.splitlines()


@pytest.mark.parametrize(
    ("advisory", "until", "failures"),
    [
        ("GHSA-old", "9999-01-01", f"- {LOCK}: GHSA-old in pkg\n"),
        ("GHSA-ignored", "9999-01-01", ""),
        (
            "GHSA-ignored",
            "2000-01-01",
            (
                f"- {LOCK}: the ignore of GHSA-ignored ended on 2000-01-01\n"
                f"- {LOCK}: GHSA-ignored in pkg\n"
            ),
        ),
    ],
)
def test_full_audit_fails_for_findings_and_expired_ignores(
    tmp_path: Path, advisory: str, until: str, failures: str
) -> None:
    findings = tmp_path / "findings.md"
    state = ("1", report(advisory))
    result = run_audit(tmp_path, state, state, f"--findings={findings}", until=until)
    assert result.returncode == bool(failures), result.stdout + result.stderr
    assert (findings.read_text() if findings.exists() else "") == failures
