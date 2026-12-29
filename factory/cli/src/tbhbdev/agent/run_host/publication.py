"""Verify build publication and publish successful review results."""

import json
from contextlib import suppress
from pathlib import Path

import httpx2

from tbhbdev.agent import afakt_answer, credentials, push, rescue, review_post
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.run_host import publication_plan, republish
from tbhbdev.agent.run_host.state import (
    GIT_TRACE_FILE,
    TIMEOUT_EXIT,
    Prepared,
    Run,
    RunInterruptedError,
)
from tbhbdev.pull_request.draft import DRAFT
from tbhbdev.support.github import tls as github_tls

NO_COMMIT = 6


NO_PUSH = 9


NO_REVIEW = 10


NO_PR = 11


NO_PUSH_MOVED = 12


SLOT_FULL = 200
REVIEW_RESERVE = 201


def post_review(run: Run, prepared: Prepared) -> int:
    if run.files.uncertain:
        run.files.write("log", "review not posted: harness shutdown unconfirmed\n")
        return NO_REVIEW
    source = review_post if run.host.afakt is None else afakt_answer
    try:
        return 0 if source.posted(run, prepared) else NO_REVIEW
    except RunInterruptedError:
        # A signal during posting follows the run interrupt path and records 143.
        raise
    except Exception as exc:  # noqa: BLE001 -- record posting failures safely.
        run.files.write("log", f"review not posted: {type(exc).__name__}\n")
        return NO_REVIEW


def github_get(run: Run, endpoint: str) -> httpx2.Response:
    _, owner, repository = repo.parts(run.request.repo)
    url = f"https://api.github.com/repos/{owner}/{repository}/{endpoint}"
    headers = {"Accept": "application/vnd.github+json"}
    if (token := credentials.fetch_token(run.request, run.settings)) is not None:
        headers["Authorization"] = f"Bearer {token}"
    return httpx2.get(
        url, headers=headers, timeout=20, verify=github_tls.public_roots()
    )


def origin_tip(run: Run) -> str | None:
    """Read the exact branch from origin. Empty means absent, None unreadable."""
    branch = publication_plan.branch_name(run.files.name, run.request.start_ref)
    try:
        response = github_get(run, f"git/ref/heads/{branch}")
        if response.status_code == httpx2.codes.NOT_FOUND:
            return ""
        response.raise_for_status()
        record = response.json()
    except OSError, ValueError, httpx2.HTTPError:
        return None
    return publication_plan.ref_tip(record, f"refs/heads/{branch}")


def origin_contains(run: Run, commit: str) -> bool | None:
    tip = origin_tip(run)
    if tip is None or not tip or tip == commit:
        return None if tip is None else bool(tip)
    # Compare pinned commits so that a concurrent push cannot change the answer.
    try:
        response = github_get(run, f"compare/{commit}...{tip}?per_page=1")
        if response.status_code == httpx2.codes.NOT_FOUND:
            return False
        response.raise_for_status()
        record = response.json()
    except OSError, ValueError, httpx2.HTTPError:
        return None
    return publication_plan.origin_ahead(record)


def read_pull_number(run: Run, branch: str) -> str | None:
    request = run.request
    _, owner, repository = repo.parts(request.repo)
    account = next(c for c in run.settings.credentials if c.account == request.account)
    try:
        token = credentials.github_token(
            request, account, build_permissions=credentials.PUSH_PERMISSIONS
        )
        if not token:
            return None
        response = httpx2.get(
            f"https://api.github.com/repos/{owner}/{repository}/pulls",
            params={"head": f"{owner}:{branch}", "state": "all", "per_page": 1},
            headers={
                "Accept": "application/vnd.github+json",
                "Authorization": f"Bearer {token}",
            },
            timeout=20,
            verify=github_tls.public_roots(),
        )
        response.raise_for_status()
        record = response.json()
    except OSError, ValueError, httpx2.HTTPError:
        return None
    return publication_plan.pull_number(record)


def record_pull_request(run: Run, branch: str) -> str | None:
    """Write the `pr` file: a number, `none` for no PR, `unknown` for a failed read."""
    number = read_pull_number(run, branch)
    run.files.write("pr", "unknown" if number is None else number or "none")
    return number


def require_pull_request(run: Run, prepared: Prepared, branch: str) -> int:
    number = record_pull_request(run, branch)
    if number:
        return 0
    if number is None:
        reason = f"cannot verify {branch}"
    else:
        reason = f"{branch} is pushed but has none"
        if (Path(prepared.paths.worktree) / DRAFT).is_file():
            reason += "; draft present"
    run.files.write("log", f"no pull request: {reason}\n")
    return NO_PR


def local_candidate_tips(
    run: Run, prepared: Prepared, recorded: str
) -> tuple[str, ...]:
    """Return distinct local tips to check for publication, ordered by ref name."""
    try:
        refs, _ = push.local_refs(Path(prepared.paths.worktree))
        base = run.files.path("base").read_text().strip()
    except OSError, ValueError:
        return ()
    return tuple(
        dict.fromkeys(
            tip
            for name, tip in sorted(refs.items())
            if (name.startswith("refs/heads/") or name == "detached HEAD")
            and tip not in (recorded, base)
        )
    )


def verify_build_commit(run: Run, prepared: Prepared, recorded: str) -> bool | None:
    published = origin_contains(run, recorded)
    if published:
        return True
    for candidate in local_candidate_tips(run, prepared, recorded):
        landed = origin_contains(run, candidate)
        if landed:
            run.files.write("head", candidate)
            return True
        if landed is None:
            published = None
    return published


def _has_stated_reason(run: Run) -> bool:
    for suffix in ("out.final", "out"):
        path = run.files.path(suffix)
        if path.is_file() and path.read_text(errors="replace").strip():
            return True
    return False


def _worktree_status(run: Run, worktree: Path) -> str:
    refs, _ = push.local_refs(worktree)
    if (tip := refs.get("HEAD") or refs.get("detached HEAD")) is None:
        message = "missing worktree HEAD"
        raise ValueError(message)
    # Use the checkout's index without loading its Git configuration.
    with push.publication(run.files.root, worktree, tip) as directory:
        return push.history_git(
            directory,
            "--git-dir",
            str(directory),
            "--work-tree",
            str(worktree),
            "--no-optional-locks",
            "status",
            "--porcelain",
            "--untracked-files=normal",
            "--ignore-submodules=dirty",
            extra_env={"GIT_INDEX_FILE": str(worktree / ".git/index")},
        )


def _missing_commit_result(run: Run, prepared: Prepared) -> int:
    reason = "the build required one (--expect-commit)"
    if run.request.role == "ci_fix" and _has_stated_reason(run):
        try:
            dirty = _worktree_status(run, Path(prepared.paths.worktree))
        except rescue.FAILURES:
            reason = "cannot check for unfinished edits"
        else:
            if not dirty:
                run.files.write(
                    "log", "no new commit: fix run ended with a stated reason\n"
                )
                return 0
            reason = "unfinished edits present"
    full_reason = f"no new commit: {reason}"
    run.end_reason = (NO_COMMIT, full_reason)
    run.files.write("log", f"{full_reason}\n")
    return NO_COMMIT


def report_push_failure(run: Run, prepared: Prepared, rc: int, detail: str) -> int:
    """Report the last push from this workspace and any affected-tests timeout."""
    sessions: set[object] = set()
    latest = None
    hook = None
    attempt = "run never pushed"
    with (
        suppress(FileNotFoundError),
        (run.tmpdir / GIT_TRACE_FILE).open(encoding="utf-8", errors="replace") as trace,
    ):
        for line in trace:
            try:
                row: dict[str, object] = json.loads(line)
            except json.JSONDecodeError:
                # Shutdown can interrupt a write to the trace.
                continue
            session = row.get("sid")
            match row.get("event"):
                case "def_repo" if row.get("worktree") == prepared.paths.worktree:
                    sessions.add(session)
                case "cmd_name" if row.get("name") == "push" and session in sessions:
                    latest, hook = session, None
                    attempt = "git push did not finish"
                case "child_start" if (
                    session == latest and row.get("hook_name") == "pre-push"
                ):
                    hook = row.get("child_id")
                case "child_exit" if (
                    session == latest
                    and hook == row.get("child_id")
                    and row.get("code")
                ):
                    attempt = "the guard refused git push"
                case "exit" if (
                    session == latest and attempt == "git push did not finish"
                ):
                    attempt = (
                        "git push failed" if row.get("code") else "git push succeeded"
                    )
                case _:
                    continue
    heading = "run timed out" if rc == TIMEOUT_EXIT else "push failed"
    reason = f"{heading}: {attempt} ({detail})"
    stage_status = ""
    prefix = "preflight: affected-tests "
    with (
        suppress(OSError),
        run.files.path("log").open(encoding="utf-8", errors="replace") as log,
    ):
        for line in log:
            if line.startswith(prefix):
                stage_status = line.removeprefix(prefix).strip()
    if stage_status.startswith("timed out") or (
        rc == TIMEOUT_EXIT and stage_status == "started"
    ):
        reason += " (affected-tests timed out)"
    run.end_reason = (rc, reason)
    run.files.write("log", f"{reason}\n")
    return rc


def require_commit(run: Run, prepared: Prepared, rc: int) -> int:
    head = run.files.path("head")
    # A recorded commit needs its push and pull request even without --expect-commit.
    if rc or not (run.request.expect_commit or head.exists()):
        return rc
    if not head.exists():
        return _missing_commit_result(run, prepared)
    if run.request.start_ref:
        result = rescue.publish(run, Path(prepared.paths.worktree), save_dirty=False)
        if result.startswith("kept local"):
            run.files.write("log", f"publication: {result}\n")
    published = verify_build_commit(run, prepared, head.read_text().strip())
    branch = publication_plan.branch_name(run.files.name, run.request.start_ref)
    if published:
        run.files.write("branch", branch)
        return require_pull_request(run, prepared, branch)
    if (
        published is False
        and run.request.start_ref is not None
        and (status := republish.republish(run, prepared)) is not None
    ):
        return status
    reason = "cannot verify" if published is None else "build commit missing from"
    return report_push_failure(run, prepared, NO_PUSH, f"{reason} {branch} on origin")
