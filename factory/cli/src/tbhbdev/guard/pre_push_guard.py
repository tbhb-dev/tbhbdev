"""Refuse protected-branch pushes, unfetched rewrites, and invalid agent branches.

A non-fast-forward update to an unprotected branch is allowed only when the
remote tip git reports is the tip this clone fetched into
``refs/remotes/<remote>/<branch>``. Start-ref runs use
``refs/remotes/<remote>/fetched/heads/<branch>`` and pin the tip at launch;
the remote tip must be that pin or a tip this run's earlier push recorded.
The hook cannot see the flag, so a plain force reports the same tip. The
command-line guard (``guard_git_hooks``) refuses plain force, and this hook
logs ``old -> new`` on stderr for every rewrite it allows.
"""

import os
import re
import sys
import tempfile
from functools import cached_property
from http.client import HTTPException
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import run_log, userconfig
from tbhbdev.config import host_names, loader
from tbhbdev.gh_app.shim import RUN_NAME_ENV, agent_operation, session_root
from tbhbdev.guard import push_rules as rules
from tbhbdev.guard.payload import Refusal
from tbhbdev.guard.signing_keys import public_keys
from tbhbdev.identity.commit.policy import AGENT_EMAIL, AGENT_IDENT
from tbhbdev.run_telemetry.refusals import send_refusal
from tbhbdev.support import preflight_gate
from tbhbdev.support.git import git, is_tbhb_dev_url
from tbhbdev.support.process import run

if TYPE_CHECKING:
    from collections.abc import Sequence

SAFE = (
    "-c",
    "core.fsmonitor=false",
    "-c",
    "core.hooksPath=/dev/null",
    "-c",
    "diff.external=",
    "-c",
    "core.pager=cat",
)
HOOK_ARGUMENTS = 2
RUN_START_REF_ENV = "TBHBDEV_RUN_START_REF"
RUN_START_COMMIT_ENV = "TBHBDEV_RUN_START_COMMIT"
RUN_START_TIP_ENV = "TBHBDEV_RUN_START_TIP"
PUSHED_TIPS_FILE = "tbhbdev-pushed-tips"
PROTECTED = frozenset({"refs/heads/main", "refs/heads/master"})
AGENT_BRANCH_PREFIX = "refs/heads/agent/"
AGENT_BRANCH_PREFIXES = (AGENT_BRANCH_PREFIX, "refs/heads/renovate/")
AGENT_KEY = Path(".config", "tbhbdev", "agent-signing-key.pub")
FINGERPRINT = re.compile(r"SHA256:\S+")
RANGE_LIMIT = 1000
TOOL_TIMEOUT = 30
HOOK = "pre-push-guard"
TOOL = "git-push"
# SHA-1 repositories write `gpgsig`, SHA-256 repositories `gpgsig-sha256`.
SIGNATURE_HEADER = re.compile(rb"gpgsig(-sha256)? ")


def agent_identity_env() -> dict[str, str]:
    """The Git variables for a commit whose signature this guard checks."""
    name = AGENT_IDENT.partition(" <")[0]
    return {
        "GIT_AUTHOR_NAME": name,
        "GIT_AUTHOR_EMAIL": AGENT_EMAIL,
        "GIT_COMMITTER_NAME": name,
        "GIT_COMMITTER_EMAIL": AGENT_EMAIL,
    }


class InspectionError(ValueError):
    """Git could not supply data needed to check the push."""


def key_fingerprint(path: str, public_key: str | None = None) -> str:
    done = run(
        ["ssh-keygen", "-l", "-f", path],
        timeout=TOOL_TIMEOUT,
        stdin=public_key.encode() if public_key is not None else None,
    )
    found = FINGERPRINT.search(done.stdout.decode(errors="replace"))
    return found[0] if done.ok and found else ""


def agent_fingerprint() -> str:
    """The fingerprint of this host's public signing key, or empty if unreadable."""
    return key_fingerprint(str(Path.home() / AGENT_KEY))


class SigningKeys:
    """Load signing keys on demand, once per push across all refs."""

    def __init__(self, *, short_sha: bool = False) -> None:
        self.short_sha = short_sha

    @cached_property
    def local(self) -> str:
        return agent_fingerprint()

    @cached_property
    def registered(self) -> set[str] | None:
        try:
            return {
                found
                for key in public_keys(timeout=5)
                if (found := key_fingerprint("-", key + "\n"))
            }
        except OSError, HTTPException, ValueError, KeyError, TypeError:
            return None

    def refusal(self, signer: str, ref: str, sha: str) -> Refusal | None:
        """Explain why a signature was refused, or return None when it passed."""
        if signer and signer == self.local:
            return None
        registered = self.registered
        if signer in (registered or ()):
            return None
        fallback = (
            " (could not fetch GitHub signing keys, checked the local key only)"
            if registered is None
            else ""
        )
        commit = sha[:7] if self.short_sha else sha
        return Refusal(
            rules.SIGNATURE,
            f"{ref}: agent commit {commit} lacks a valid agent signature{fallback}; "
            "push refused",
        )


def signature_fingerprint(raw: bytes) -> str:
    """The fingerprint of a commit's SSH signature, or empty if it has none."""
    head, _, _ = raw.partition(b"\n\n")
    lines = head.split(b"\n")
    start = next((i for i, x in enumerate(lines) if SIGNATURE_HEADER.match(x)), -1)
    if start < 0:
        return ""
    end = start + 1
    while end < len(lines) and lines[end].startswith(b" "):
        end += 1
    signature = b"\n".join(
        [
            SIGNATURE_HEADER.sub(b"", lines[start]),
            *(x[1:] for x in lines[start + 1 : end]),
        ]
    )
    rest = b"\n".join(lines[:start] + lines[end:]) + raw[len(head) :]
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "signature"
        path.write_bytes(signature + b"\n")
        done = run(
            ["ssh-keygen", "-Y", "check-novalidate", "-n", "git", "-s", str(path)],
            timeout=TOOL_TIMEOUT,
            stdin=rest,
        )
    found = FINGERPRINT.search((done.stdout + done.stderr).decode(errors="replace"))
    return found[0] if done.ok and found else ""


def remote_tips() -> list[str]:
    """The tips of every remote-tracking ref and tag a pushed branch builds on."""
    code, out = git(
        *SAFE, "for-each-ref", "--format=%(objectname)", "refs/remotes", "refs/tags"
    )
    if code:
        message = "git for-each-ref could not list remote-tracking refs and tags"
        raise InspectionError(message)
    return out.split()


def known_objects(shas: list[str]) -> list[str]:
    """The shas this clone holds, from one ``cat-file --batch-check`` call."""
    done = run(
        ["git", *SAFE, "cat-file", "--batch-check=%(objectname)"],
        timeout=TOOL_TIMEOUT,
        stdin="".join(f"{sha}\n" for sha in shas).encode(),
    )
    if not done.ok:
        message = "git cat-file --batch-check could not inspect the push's objects"
        raise InspectionError(message)
    rows = done.stdout.decode(errors="replace").splitlines()
    return [row for row in rows if not row.endswith(" missing")]


def pushed_commits(
    local: str, exclude: list[str], directory: Path | None = None
) -> tuple[int, list[str]]:
    """The commits reachable from ``local`` but not from ``exclude``, capped."""
    done = run(
        ["git", *SAFE, "rev-list", f"--max-count={RANGE_LIMIT + 1}", "--stdin"],
        timeout=TOOL_TIMEOUT,
        stdin=("\n".join([local, "--not", *exclude]) + "\n").encode(),
        cwd=directory,
    )
    return (0 if done.ok else 1), done.stdout.decode(errors="replace").split()


def commit_bytes(sha: str, directory: Path | None = None) -> bytes:
    """The commit object as git stores it, byte for byte."""
    done = run(
        ["git", *SAFE, "cat-file", "commit", sha],
        timeout=TOOL_TIMEOUT,
        cwd=directory,
    )
    if not done.ok or not done.stdout:
        message = f"git cat-file could not read commit {sha}"
        raise InspectionError(message)
    return done.stdout


def agent_commit_problems(
    ref: str,
    local: str,
    exclude: list[str],
    keys: SigningKeys,
    directory: Path | None = None,
) -> list[Refusal]:
    """Check signatures for newly pushed agent commits.

    ``exclude`` holds remote tips and, for a managed run, its starting commit.
    A failed listing or a range over RANGE_LIMIT refuses the push.
    """
    code, shas = pushed_commits(local, exclude, directory)
    if code:
        return [
            Refusal(
                rules.COMMIT_LIST,
                f"{ref}: cannot list the commits to push; push refused",
            )
        ]
    if len(shas) > RANGE_LIMIT:
        message = f"{ref}: the push adds over {RANGE_LIMIT} commits; push refused"
        return [Refusal(rules.COMMIT_LIMIT, message)]
    problems: list[Refusal] = []
    for sha in shas:
        raw = commit_bytes(sha, directory)
        headers = raw.partition(b"\n\n")[0].split(b"\n")
        idents = [
            next((line for line in headers if line.startswith(role)), b"")
            for role in (b"author ", b"committer ")
        ]
        if not any(f"<{AGENT_EMAIL}>".encode() in ident for ident in idents):
            continue
        if problem := keys.refusal(signature_fingerprint(raw), ref, sha):
            problems.append(problem)
    return problems


def fetched_tip(remote: str, ref: str, start_ref: str | None) -> str:
    """The tip of the remote-tracking branch for a pushed ref, or empty."""
    if not ref.startswith("refs/heads/"):
        return ""
    branch = ref.removeprefix("refs/heads/")
    tracking = f"fetched/heads/{branch}" if ref == start_ref else branch
    code, out = git(
        *SAFE,
        "rev-parse",
        "--verify",
        "--quiet",
        f"refs/remotes/{remote}/{tracking}^{{commit}}",
    )
    return "" if code else out


def split_ref(run_name: str) -> str:
    """The one new branch a start-ref run may create, for a split-off pull request."""
    return f"refs/heads/agent/{run_name}-split"


def destination_problem(
    ref: str, *, deleting: bool, agent_push: bool, run_name: str, start_ref: str | None
) -> Refusal | None:
    """The refusal for a disallowed push destination, or None when allowed."""
    branch = start_ref or f"refs/heads/agent/{run_name}"
    split = split_ref(run_name) if start_ref else None
    if run_name and ref.startswith("refs/heads/") and ref not in (branch, split):
        return Refusal(rules.RUN_BRANCH, f"{ref}: this run may only push {branch}")
    if ref in PROTECTED:
        message = (
            "push to a protected branch refused; "
            "push a new branch and open a pull request"
        )
        return Refusal(rules.PROTECTED, f"{ref}: {message}")
    if deleting and ref in (start_ref, split) and run_name:
        return Refusal(
            rules.RUN_DELETION,
            f"{ref}: deletion refused; this run may only update its start ref "
            "or create its split ref",
        )
    if agent_push and ref.startswith("refs/heads/") and ref != start_ref:
        if deleting and not ref.startswith(AGENT_BRANCH_PREFIX):
            return Refusal(
                rules.AGENT_DELETION,
                f"{ref}: deletion refused; agents may delete only agent/ branches",
            )
        if not ref.startswith(AGENT_BRANCH_PREFIXES):
            return Refusal(
                rules.AGENT_BRANCH,
                f"{ref}: push refused; push to an agent/<name> branch instead",
            )
    return None


def update_problems(
    remote: str,
    row: tuple[str, str, str],
    tips: Sequence[str],
    keys: SigningKeys,
    start_ref: str | None,
) -> list[Refusal]:
    """The signature and fast-forward refusals for one pushed ref."""
    local, ref, old = row
    exclude = known_objects([*tips, old] if old.strip("0") else list(tips))
    problems = agent_commit_problems(ref, local, exclude, keys)
    ancestry = (
        git(*SAFE, "merge-base", "--is-ancestor", old, local)[0]
        if old.strip("0")
        else 0
    )
    if ancestry:
        if fetched_tip(remote, ref, start_ref) != old:
            problems.append(
                Refusal(
                    rules.NON_FAST_FORWARD,
                    f"{ref}: non-fast-forward push refused; the remote tip is not "
                    "the fetched one, so fetch and push with --force-with-lease",
                )
            )
        elif ancestry == 1:
            print(f"pre-push-guard: {ref} rewritten {old} -> {local}", file=sys.stderr)
        else:
            problems.append(
                Refusal(
                    rules.ANCESTRY,
                    f"{ref}: git merge-base could not check ancestry; push refused",
                )
            )
    return problems


def ref_problems(
    remote: str,
    row: tuple[str, str, str],
    tips: Sequence[str],
    keys: SigningKeys,
    start_ref: str | None,
) -> list[Refusal]:
    """The refusals for one pushed ref: LOCAL, REF, and the remote's OLD value."""
    local, ref, old = row
    if not local.strip("0"):
        return []
    if ref != start_ref:
        return update_problems(remote, row, tips, keys, start_ref)
    if not old.strip("0"):
        message = f"{ref}: the start ref must already exist; push refused"
        return [Refusal(rules.START_REF_MISSING, message)]
    code, git_dir = git(*SAFE, "rev-parse", "--absolute-git-dir")
    if code:
        message = f"{ref}: cannot find the git directory; push refused"
        return [Refusal(rules.GIT_DIR, message)]
    # Outside the read-only hooks directory, so the guard can append to it.
    pushed_tips = Path(git_dir) / PUSHED_TIPS_FILE
    own = pushed_tips.read_text("utf-8").split() if pushed_tips.exists() else []
    if old not in (os.environ.get(RUN_START_TIP_ENV), *own):
        message = f"{ref}: remote tip changed since fetch; push refused"
        return [Refusal(rules.TIP_CHANGED, message)]
    problems = update_problems(remote, row, tips, keys, start_ref)
    if not problems:
        # A recorded sha cannot be a stale accept: the remote shows it as its
        # tip only after a push of that sha landed. A push that fails after
        # this hook leaves the remote at the launch pin, which still matches.
        with pushed_tips.open("a", encoding="utf-8") as record:
            record.write(f"{local}\n")
    return problems


def preflight_problems(
    rows: Sequence[tuple[str, str, str]], *, agent_push: bool
) -> list[Refusal]:
    if not agent_push:
        return []
    return [
        Refusal(rules.PREFLIGHT, f"{ref}: {reason}")
        for local, ref, _ in rows
        if ref.startswith("refs/heads/")
        and local.strip("0")
        and (reason := preflight_gate.check(local))
    ]


def known_tips(run_name: str) -> list[str]:
    """Remote tips, plus a managed run's start commit, whose history is not new."""
    tips = remote_tips()
    if run_name and (start_commit := os.environ.get(RUN_START_COMMIT_ENV)):
        tips.append(start_commit)
    return tips


def _push_rows(lines: Sequence[str]) -> list[tuple[str, str, str]] | None:
    """Parse push rows, returning None if a new branch contains a host name."""
    rows: list[tuple[str, str, str]] = []
    known_hosts: set[str] | None = None
    for line in lines:
        _, local, ref, old = line.split()  # ValueError: main() refuses the push
        if ref.startswith("refs/heads/") and local.strip("0") and not old.strip("0"):
            if known_hosts is None:
                known_hosts = loader.known_host_names()
            if host_names.contains_host_name(
                ref.removeprefix("refs/heads/"), known_hosts
            ):
                return None
        rows.append((local, ref, old))
    return rows


def push_problems(
    remote: str, lines: Sequence[str], *, agent_push: bool, run_name: str
) -> list[Refusal]:
    rows = _push_rows(lines)
    if rows is None:
        message = "push refused because the branch name contains a host name"
        return [Refusal(rules.HOST_NAME, message)]
    tips = known_tips(run_name)
    keys = SigningKeys()
    problems = preflight_problems(rows, agent_push=agent_push)
    start_ref = os.environ.get(RUN_START_REF_ENV) if run_name else None
    for row in rows:
        local, ref, _ = row
        problem = destination_problem(
            ref,
            deleting=not local.strip("0"),
            agent_push=agent_push,
            run_name=run_name,
            start_ref=start_ref,
        )
        if not problem and ref == split_ref(run_name) and row[2].strip("0"):
            problem = Refusal(
                rules.SPLIT_ONCE,
                f"{ref}: the split ref may only be created once; push refused",
            )
        if problem:
            problems.append(problem)
        else:
            problems.extend(ref_problems(remote, row, tips, keys, start_ref))
    return problems


def inspect_push(remote: str, target: str, lines: Sequence[str]) -> list[Refusal]:
    """Require managed identity for agent pushes to the org."""
    if not target.strip():
        message = "cannot determine the push destination"
        raise InspectionError(message)
    run_name = os.environ.get(RUN_NAME_ENV, "")
    agent_org_push = is_tbhb_dev_url(target) and agent_operation(os.environ)
    if agent_org_push and not run_name.strip():
        message = (
            f"{RUN_NAME_ENV} is missing; push from a managed agent run "
            "with its hooks installed (install clone hooks with "
            "`tbhbdev install`)"
        )
        raise InspectionError(message)
    agent_push = agent_org_push or session_root(os.environ) is not None
    return push_problems(remote, lines, agent_push=agent_push, run_name=run_name)


def main(argv: list[str], prog: str) -> int:
    if len(argv) != HOOK_ARGUMENTS:
        print(f"usage: {prog} REMOTE URL", file=sys.stderr)
        return 1
    for variable in ("SKIP", "PREK_SKIP"):
        if os.environ.get(variable):
            message = f"pre-push-guard: {variable} is set; push refused"
            print(message, file=sys.stderr)
            run_log.record_refusal("pre-push", message)
            return 1
    try:
        problems = inspect_push(argv[0], argv[1], sys.stdin.read().splitlines())
    except (InspectionError, OSError, userconfig.ConfigError) as exc:
        problems = [Refusal(rules.INSPECTION, f"pre-push-guard: {exc}; push refused")]
    except ValueError:
        message = "pre-push-guard: cannot inspect push; push refused"
        problems = [Refusal(rules.UNREADABLE, message)]
    for problem in problems:
        send_refusal(problem.rule, TOOL, HOOK)
        print(problem, file=sys.stderr)
        run_log.record_refusal("pre-push", problem)
    return int(bool(problems))
