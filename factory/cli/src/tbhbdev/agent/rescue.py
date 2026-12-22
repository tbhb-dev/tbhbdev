"""Save and publish a failed build's work from the launcher."""

import re
import subprocess  # nosec B404
import tempfile
import time
from contextlib import contextmanager
from functools import partial
from typing import TYPE_CHECKING, Protocol
lazy from pathlib import Path

from tbhbdev.agent import credentials, process_group, push
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.decisions import request as requests
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.gh_app.runtime import GitHubAppError
from tbhbdev.guard import pre_push_guard, secret_scan
from tbhbdev.support import host_tools, process

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent import runfiles
    from tbhbdev.agent.model import RunRequest, Settings

# The subject of the commit that saves a failed run's dirty checkout. It is a
# conventional subject, so the commit subject check accepts it.
SAVE = "chore(agent): rescue the saved work of a failed run"
FAILURES = (OSError, ValueError, subprocess.SubprocessError)
FINDING = 3
SCAN_SECONDS = 60
SIGN_SECONDS = 15
# Added to the run's name for the branch that takes uncommitted work when the
# run's own branch is already on origin and might back a pull request. A run name
# cannot hold a dot, so this is never another run's branch.
RESCUE_SUFFIX = ".rescue"
VENDORED_RULES = "lib/rules/lint/gitleaks/base.toml"


class Run(Protocol):
    """The launcher's run: its files, request and settings."""

    files: runfiles.RunFiles
    request: RunRequest
    settings: Settings


class UnsignableError(Exception):
    """The launcher cannot sign the rescue commit."""


def on_fault(
    run: Run, workspace: Path | None, rc: int, signing: str | None = None
) -> None:
    """Save and publish unpublished build work at run end."""
    if workspace is None or run.request.profile is not Profile.BUILD:
        return
    if not all(run.files.path(name).exists() for name in ("launched", "base")):
        return
    if moved_on(run):
        return
    result = _name_clone("kept local: harness shutdown unconfirmed", workspace)
    if not run.files.uncertain:
        result = publish(run, workspace, save_dirty=rc != 0, signing=signing)
    run.files.write("publication", result)
    if rc == 0 and result == "nothing to publish":
        return
    exit_note = f" (exit_code={rc})" if result.startswith("published") and rc else ""
    run.files.write("log", f"fault publication: {result}{exit_note}\n")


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


def publish(
    run: Run, workspace: Path, *, save_dirty: bool = True, signing: str | None = None
) -> str:
    """Publish the run's work, or say why it stays in WORKSPACE."""
    result = _publish_pinned(run, workspace, save_dirty=save_dirty, signing=signing)
    return _name_clone(result, workspace)


def _name_clone(result: str, workspace: Path) -> str:
    if not result.startswith("kept local"):
        return result
    return f"{result}; work in {workspace}"


def _publish_pinned(
    run: Run, workspace: Path, *, save_dirty: bool, signing: str | None
) -> str:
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
                    directory,
                    workspace,
                    ref if on_branch else "HEAD",
                    message,
                    signing,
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
            return publish_commit(run, directory, base, tip, rescued=saved is not None)
    except UnsignableError as exc:
        return f"kept local: cannot sign the rescue commit ({exc})"
    except Invalid as exc:
        return f"kept local: {exc}"
    except (*FAILURES, GitHubAppError) as exc:
        return f"kept local: {failure}: {type(exc).__name__}: {_detail(exc)}"[:300]


def _detail(exc: Exception) -> str:
    # Never format subprocess errors with str(): it would leak command arguments.
    if isinstance(exc, subprocess.CalledProcessError):
        return f"exit status {exc.returncode}"
    if isinstance(exc, subprocess.TimeoutExpired):
        return f"timed out after {exc.timeout} seconds"
    return str(exc)


@contextmanager
def commit_signer(
    key: str | None,
) -> Generator[tuple[tuple[str, ...], dict[str, str]]]:
    """Hold the account's signing key in a launcher-owned agent for one commit.

    The run's own agent has stopped by now, and its socket sat where the
    harness could write. Yields the Git arguments and environment that sign as
    the agent account.
    """
    if key is None:
        message = "no signing key"
        raise UnsignableError(message)
    with tempfile.TemporaryDirectory(prefix="rk-") as temporary:
        socket = Path(temporary) / "ssh.sock"
        try:
            agent = credentials.signing_agent(
                key, Path(temporary), time.monotonic() + SIGN_SECONDS
            )
        except (*FAILURES, Invalid) as exc:
            message = f"signing agent failed: {type(exc).__name__}"
            raise UnsignableError(message) from None
        try:
            yield _signing_setup(socket)
        finally:
            with process_group.ignore_signals():
                if process_group.stop_started(agent.pid, 0, agent.poll) is not False:
                    agent.wait()


def _signing_setup(socket: Path) -> tuple[tuple[str, ...], dict[str, str]]:
    listed = process.run(
        [host_tools.resolve("ssh-add"), "-L"],
        timeout=SIGN_SECONDS,
        options=process.Options(env={"SSH_AUTH_SOCK": str(socket)}),
    )
    public = listed.stdout.decode(errors="replace").partition("\n")[0]
    if not listed.ok or not public:
        message = "signing agent holds no key"
        raise UnsignableError(message)
    config = ("gpg.format=ssh", f"user.signingkey=key::{public}")
    env = pre_push_guard.agent_identity_env() | {"SSH_AUTH_SOCK": str(socket)}
    return tuple(part for item in config for part in ("-c", item)), env


def save_checkout(
    directory: Path, checkout: Path, ref: str, message: str, signing: str | None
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
        # Sign first: without a key the index and the files stay untouched.
        with stream, commit_signer(signing) as (config, identity):
            git("add", "-A")
            commit = (*config, "commit", "--gpg-sign", "-m", message)
            try:
                git(*commit, extra_env=env | identity)
            except subprocess.CalledProcessError as exc:
                detail = f"git commit exit status {exc.returncode}"
                raise UnsignableError(detail) from None
            tip = git("rev-parse", "HEAD").strip()
            stream.write(tip + "\n")
        lock.replace(destination)
    except BaseException:
        lock.unlink(missing_ok=True)
        raise
    return tip


def publish_commit(
    run: Run, directory: Path, base: str, tip: str, *, rescued: bool = False
) -> str:
    """Send the scanned object with a single, unforced refspec.

    A ``rescued`` tip holds work the run never committed. It goes to a separate
    branch when the run's own branch is already on origin.
    """
    request = run.request
    start_ref = request.start_ref
    ref = f"refs/heads/agent/{run.files.name}"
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
    own = remote_ref.removeprefix("refs/heads/")
    current = git("ls-remote", "--refs", url, remote_ref)
    # A start ref is the run's published branch, even if it has since gone.
    if separate := rescued and bool(start_ref or current):
        remote_ref = f"{ref}{RESCUE_SUFFIX}"
        current = git("ls-remote", "--refs", url, remote_ref)
    at_tip = current == f"{tip}\t{remote_ref}"
    if reason := _remote_skip(
        directory,
        base,
        tip,
        at_tip=at_tip,
        # A rescue branch is new, even when its edits undo the run's commits.
        at_start=not separate
        and current == (f"{base}\t{start_ref}" if start_ref else ""),
    ):
        if at_tip:
            # The run already pushed its branch; the end record names it.
            run.files.write("branch", remote_ref.removeprefix("refs/heads/"))
        return reason
    if not separate and _start_moved(run, directory, base, tip, current):
        return "kept local: start ref moved"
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
    pushed = remote_ref.removeprefix("refs/heads/")
    # The branch file keeps naming the run's branch, which any PR is on.
    run.files.write("branch", own if separate else pushed)
    note = f" rescue to {pushed}; left {own} unchanged" if separate else ""
    return f"published{note}"


def _start_moved(run: Run, directory: Path, base: str, tip: str, current: str) -> bool:
    """Tell whether someone else moved the start ref since the run began.

    An earlier push of this run's own may have moved it; ``tip`` must then
    descend from what it pushed.
    """
    start_ref = run.request.start_ref
    if not start_ref or current == f"{base}\t{start_ref}":
        return False
    branch = run.files.path("branch")
    previous, _, current_ref = current.partition("\t")
    if (
        current_ref != start_ref
        or not branch.exists()
        or f"refs/heads/{branch.read_text().strip()}" != start_ref
    ):
        return True
    push.history_git(directory, "merge-base", "--is-ancestor", previous, tip)
    return False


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
