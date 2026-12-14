"""Save and publish a failed build's work from the launcher."""

import re
import subprocess  # nosec B404
from functools import partial
from typing import TYPE_CHECKING, Protocol
lazy from pathlib import Path

from tbhbdev.agent import credentials, push
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.decisions import request as requests
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.gh_app.runtime import GitHubAppError
from tbhbdev.guard import pre_push_guard, secret_scan
from tbhbdev.support import host_tools, process

if TYPE_CHECKING:
    from tbhbdev.agent import runfiles
    from tbhbdev.agent.model import RunRequest, Settings

# The subject of the commit that saves a failed run's dirty checkout. It is a
# conventional subject, so the commit subject check accepts it.
SAVE = "chore(agent): rescue the saved work of a failed run"
FAILURES = (OSError, ValueError, subprocess.SubprocessError)
FINDING = 3
SCAN_SECONDS = 60
VENDORED_RULES = "lib/rules/lint/gitleaks/base.toml"


class Run(Protocol):
    """The launcher's run: its files, request and settings."""

    files: runfiles.RunFiles
    request: RunRequest
    settings: Settings


def on_fault(run: Run, workspace: Path | None, rc: int) -> str | None:
    """Save and publish unpublished build work at run end.

    Return the publication result when the launcher should try a draft pull
    request for it, and None when it should not.
    """
    if workspace is None or run.request.profile is not Profile.BUILD:
        return None
    if not all(run.files.path(name).exists() for name in ("launched", "base")):
        return None
    if moved_on(run):
        return None
    result = "kept local: harness shutdown unconfirmed"
    if not run.files.uncertain:
        result = publish(run, workspace, save_dirty=rc != 0)
    run.files.write("publication", result)
    if rc == 0 and result == "nothing to publish":
        return None if _has_pull_request(run) else result
    exit_note = f" (exit_code={rc})" if result == "published" and rc else ""
    run.files.write("log", f"fault publication: {result}{exit_note}\n")
    return result


def _has_pull_request(run: Run) -> bool:
    """Tell whether the `pr` file holds a number or an unreadable lookup."""
    path = run.files.path("pr")
    return path.exists() and path.read_text().strip() != "none"


def moved_on(run: Run) -> bool:
    """Tell whether the run's branch left its start ref or was replayed."""
    branch = run.files.path("branch")
    if not ((start_ref := run.request.start_ref) and branch.exists()):
        return False
    if f"refs/heads/{branch.read_text().strip()}" != start_ref:
        return True
    # Republish records its replayed tip without updating the worktree.
    log = run.files.path("log")
    if not log.exists():
        return False
    with log.open() as lines:
        return any(line.startswith("republish: replayed onto ") for line in lines)


def publish(run: Run, workspace: Path, *, save_dirty: bool = True) -> str:
    """Pin the exact commit to scan and publish to the run's destination."""
    ref = f"refs/heads/agent/{run.files.name}"
    failure = "could not save the run checkout"
    try:
        base = run.files.path("base").read_text().strip()
        refs, checkout = push.local_refs(workspace)
        parent = refs.get("HEAD", refs.get("detached HEAD", ""))
        on_branch = checkout == f"ref: {ref}"
        with push.publication(run.files.root, workspace, parent) as directory:
            message = f"{SAVE}\n\n{requests.maker_trailer(run.request, run.files.name)}"
            saved = (
                save_checkout(
                    directory, workspace, ref if on_branch else "HEAD", message
                )
                if save_dirty
                else None
            )
            tip = saved or parent
            if saved or (on_branch and tip != base):
                run.files.write("head", tip)
            if not on_branch:
                return "kept local: checkout left the run branch"
            if tip == base:
                return "nothing to publish"
            failure = "could not publish the run branch"
            return publish_commit(run, directory, ref, base, tip)
    except Invalid as exc:
        return f"kept local: {exc}"
    except (*FAILURES, GitHubAppError) as exc:
        # Never format subprocess errors with str(): it would leak command arguments.
        if isinstance(exc, subprocess.CalledProcessError):
            detail = f"exit status {exc.returncode}"
        elif isinstance(exc, subprocess.TimeoutExpired):
            detail = f"timed out after {exc.timeout} seconds"
        else:
            detail = str(exc)
        return f"kept local: {failure}: {type(exc).__name__}: {detail}"[:300]


def save_checkout(
    directory: Path, checkout: Path, ref: str, message: str
) -> str | None:
    """Stage with private Git metadata and save the snapshot under a ref lock."""
    index = checkout / ".git/index"
    objects = checkout / ".git/objects"
    merge_head = checkout / ".git/MERGE_HEAD"
    destination = checkout / ".git" / ref
    paths = (index, objects, merge_head, destination.parent, *objects.iterdir())
    if any(path.resolve() != path for path in paths):
        message = "unexpected symlink in run Git metadata"
        raise OSError(message)
    location = ("--git-dir", str(directory), "--work-tree", str(checkout))
    env = {"GIT_INDEX_FILE": str(index), "GIT_OBJECT_DIRECTORY": str(objects)}
    git = partial(push.history_git, directory, *location, extra_env=env)
    status = ("status", "--porcelain", "-uall", "--ignore-submodules=dirty")
    merging = merge_head.is_file()
    if not merging and not git("--no-optional-locks", *status):
        return None
    if merging:
        parents = merge_head.read_text()
        if not re.fullmatch(r"(?:[0-9a-f]{40}\n)+", parents):
            message = "invalid run MERGE_HEAD"
            raise ValueError(message)
        (directory / "MERGE_HEAD").write_text(parents)
        (directory / "MERGE_MODE").write_text("no-ff")
    destination.parent.mkdir(parents=True, exist_ok=True)
    lock = destination.with_name(destination.name + ".lock")
    stream = lock.open("x")
    try:
        with stream:
            git("add", "-A")
            git("commit", "--no-gpg-sign", "-m", message)
            tip = git("rev-parse", "HEAD").strip()
            stream.write(tip + "\n")
        lock.replace(destination)
    except BaseException:
        lock.unlink(missing_ok=True)
        raise
    return tip


def publish_commit(run: Run, directory: Path, ref: str, base: str, tip: str) -> str:
    """Send the scanned object with a single, unforced refspec."""
    request = run.request
    start_ref = request.start_ref
    remote_ref = start_ref or ref
    if problem := pre_push_guard.destination_problem(
        remote_ref,
        deleting=False,
        agent_push=True,
        run_name=run.files.name,
        start_ref=start_ref,
    ):
        return f"kept local: {problem}"
    host, owner, name = repo.parts(request.repo)
    url = f"https://{host}/{owner}/{name}.git"
    account = next(c for c in run.settings.credentials if c.account == request.account)
    token = credentials.fresh_token(request, account)
    git = partial(push.remote_git, directory, token=token)
    current = git("ls-remote", "--refs", url, remote_ref)
    at_tip = current == f"{tip}\t{remote_ref}"
    if reason := _remote_skip(
        directory,
        base,
        tip,
        at_tip=at_tip,
        at_start=current == (f"{base}\t{start_ref}" if start_ref else ""),
    ):
        if at_tip:
            # The run already pushed its branch; the end record names it.
            run.files.write("branch", remote_ref.removeprefix("refs/heads/"))
        return reason
    if start_ref and current != f"{base}\t{start_ref}":
        branch = run.files.path("branch")
        previous, _, current_ref = current.partition("\t")
        if (
            current_ref != start_ref
            or not branch.exists()
            or f"refs/heads/{branch.read_text().strip()}" != start_ref
        ):
            return "kept local: start ref moved"
        push.history_git(directory, "merge-base", "--is-ancestor", previous, tip)
    # Run checkout refs are writable by the harness. Fetch the default branch
    # from the publication remote and pin its tip in the protected repository.
    git(
        "fetch",
        "--no-tags",
        "--no-recurse-submodules",
        "--no-auto-maintenance",
        "--",
        url,
        "HEAD",
    )
    main = push.history_git(
        directory, "rev-parse", "--verify", "FETCH_HEAD^{commit}"
    ).strip()
    exclude = [main, base] if start_ref else [main]
    if problem := scan(directory, base, tip, exclude):
        return f"kept local: {problem}"
    if problems := pre_push_guard.agent_commit_problems(
        remote_ref,
        tip,
        exclude,
        pre_push_guard.SigningKeys(short_sha=True),
        directory=directory,
    ):
        return f"kept local: {problems[0]}"
    refspec = f"{tip}:{remote_ref}"
    git("push", "--no-follow-tags", "--recurse-submodules=no", "--", url, refspec)
    run.files.write("branch", remote_ref.removeprefix("refs/heads/"))
    return "published"


def _remote_skip(
    directory: Path,
    base: str,
    tip: str,
    *,
    at_tip: bool,
    at_start: bool,
) -> str | None:
    """Return a skip status when the remote already matches or has no diff."""
    if at_tip:
        return "nothing to publish"
    if at_start and not push.history_git(directory, "diff", "--name-only", base, tip):
        return "no work to rescue"
    return None


def scan(directory: Path, base: str, tip: str, exclude: list[str]) -> str | None:
    """Scan the outgoing range with the host policy and the committed rules."""
    try:
        config = write_policy(directory, base)
        diff = (
            "--text",
            "--diff-merges=remerge",
            tip,
            *(f"^{sha}" for sha in exclude),
        )
        stats = push.history_git(directory, "log", "--format=", "--numstat", *diff)
        report = directory / "finding.tmpl"
        report.write_text("{{range .}}{{.Commit}} {{.RuleID}}\n{{end}}")
        flags = ("--no-banner", "--no-color", "--redact", f"--exit-code={FINDING}")
        args = (
            *flags,
            "--config",
            str(config),
            f"--log-opts={' '.join(diff)}",
            "--report-format=template",
            "--report-path=-",
            f"--report-template={report}",
        )
        done = process.run(
            [host_tools.resolve("gitleaks"), "git", *args, str(directory)],
            timeout=SCAN_SECONDS,
            cwd=directory,
            options=process.Options(
                env={
                    "PATH": host_tools.search(),
                    "GIT_CONFIG_GLOBAL": "/dev/null",
                    "GIT_CONFIG_NOSYSTEM": "1",
                    "GIT_NO_REPLACE_OBJECTS": "1",
                },
            ),
        )
    except FAILURES:
        return "secret scan unavailable"
    if done.outcome in (process.Outcome.TIMED_OUT, process.Outcome.MISSING):
        return "secret scan unavailable"
    stdout = done.stdout.decode(errors="replace")
    stderr = done.stderr.decode(errors="replace")
    if done.returncode == FINDING:
        found = re.match(r"([0-9a-f]{40}(?:[0-9a-f]{24})?) ([\w.-]+)\n", stdout)
        where = f" in commit {found[1][:7]} (rule {found[2]})" if found else ""
        return f"secret scan found a secret{where}"
    # Gitleaks can exit zero when its Git subprocess fails.
    if done.returncode or re.search(r"\bERR\b", stderr):
        return "secret scan unavailable"
    added_lines = re.search(r"(?m)^[1-9][0-9]*\t", stats)
    scanned = re.search(r"\b[1-9][0-9]* commits scanned\b", stderr)
    return "secret scan unavailable" if added_lines and not scanned else None


def write_policy(directory: Path, base: str) -> Path:
    """Extend the run's starting policy with the host's public scan rules."""
    name = secret_scan.GITLEAKS_EXTENDS
    private = secret_scan.private_config().read_text()
    reduced = secret_scan.without_name_rules(private, secret_scan.REPO_RULES)
    private, paths = secret_scan.EXTENDS_PATH.subn(rf'\g<1>"{name}"', reduced or "")
    if not paths or not secret_scan.CANARY.search(private):
        message = "invalid private gitleaks config"
        raise ValueError(message)
    policy = push.history_git(directory, "show", f"{base}:{name}")
    if push.history_git(directory, "ls-tree", base, "--", VENDORED_RULES):
        rules = push.history_git(directory, "show", f"{base}:{VENDORED_RULES}")
        (directory / "base.toml").write_text(rules)
        policy += '\n[extend]\npath = "base.toml"\n'
    else:
        policy = secret_scan.with_base(policy)
    (directory / name).write_text(policy)
    config = directory / "private.toml"
    config.write_text(private)
    return config
