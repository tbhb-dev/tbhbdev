"""Coordinate checkout of a fresh workspace from the host mirror."""

import contextlib
import os
import shutil
import stat
import subprocess  # nosec B404
from contextlib import ExitStack
from pathlib import Path
lazy from collections.abc import Callable, Iterator, Mapping

from tbhbdev.agent import go_sections, host_tools, runfiles, worktree_hooks
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.decisions.request import check_fetch_refs
from tbhbdev.agent.model import Invalid, Profile, RunRequest
from tbhbdev.agent.worktree import clone as worktree_clone
from tbhbdev.agent.worktree import errors as worktree_errors
from tbhbdev.agent.worktree import git as worktree_git
from tbhbdev.agent.worktree import mirror as worktree_mirror
from tbhbdev.install.model import InstallError
lazy from tbhbdev.install import check_tools


def discard_unlaunched(workspace: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        (workspace / ".git/hooks").chmod(stat.S_IRWXU)
    with contextlib.suppress(FileNotFoundError):
        shutil.rmtree(workspace)


def read_tree_path(mirror: Path, commit: str) -> Path:
    """The shared read-only tree of COMMIT, one per host."""
    return mirror.with_name(f"{mirror.name}-read-trees") / commit


def _modes(tree: Path) -> Iterator[Path]:
    for root, directories, files in os.walk(tree):
        yield Path(root)
        for name in (*directories, *files):
            path = Path(root, name)
            if not path.is_symlink():
                yield path


def is_sealed(tree: Path, commit: str) -> bool:
    """Whether TREE is at COMMIT, clean, and has no write bit anywhere."""
    try:
        head = worktree_git.run(tree, "rev-parse", "HEAD")
        status = worktree_git.run(tree, "status", "--porcelain", "--ignored")
    except subprocess.SubprocessError, OSError:
        return False
    return (
        head == commit
        and not status
        and not any(path.lstat().st_mode & 0o222 for path in _modes(tree))
    )


def seal(tree: Path) -> None:
    for path in _modes(tree):
        path.chmod(path.lstat().st_mode & ~0o222)


def discard_tree(tree: Path) -> None:
    for path in _modes(tree):
        path.chmod(path.lstat().st_mode | stat.S_IWUSR)
    shutil.rmtree(tree)


def ensure_read_tree(
    mirror: Path, commit: str, clone_tree: Callable[[Path], None]
) -> Path:
    """Make the shared tree of COMMIT usable and return it.

    A dirty or writable tree is recreated through CLONE_TREE, never reused. The
    caller holds the mirror lock.
    """
    tree = read_tree_path(mirror, commit)
    if tree.exists():
        if is_sealed(tree, commit):
            return tree
        discard_tree(tree)
    runfiles.private_dir(tree.parent)
    clone_tree(tree)
    worktree_git.run(tree, "checkout", "--detach", commit, "--")
    seal(tree)
    return tree


def ensure_clone_directory(clone: Path) -> None:
    if any(p.is_symlink() for p in (clone, *clone.parents[:3])):
        message = "repo clone paths must not be symbolic links"
        raise Invalid(message)
    with worktree_errors.preparation_step("repo clone directory"):
        # The run's clone is standalone, so the account's own clone is only a parent.
        clone.mkdir(parents=True, exist_ok=True)


def prepare_check_tools(
    worktree: Path, name: str, env: Mapping[str, str] | None
) -> None:
    try:
        host_tools.require_check_tools(worktree, env)
    except Invalid as refusal:
        outcome = "installed"
        failure = None
        try:
            check_tools.install_checkout(worktree)
        except (InstallError, OSError, TimeoutError) as exc:
            failure = worktree_errors.safe_preparation_detail(str(exc))
            outcome = f"failed: {failure}"
        try:
            host_tools.require_check_tools(worktree, env)
        except Invalid:
            if failure is None:
                outcome = "installed, but the pins still differ"
                raise
        finally:
            with worktree_errors.preparation_step("check tool install log"):
                logs = runfiles.state_home(Path.home()) / "tbhbdev" / "agent-runs"
                runfiles.RunFiles(logs, name).write(
                    "log", f"pinned check tools install attempt: {outcome}\n"
                )
        if failure is not None:
            raise refusal from None


def prepare_hooks(
    workspace: Path,
    name: str,
    start: str,
    env: Mapping[str, str] | None,
    start_ref: str | None,
) -> None:
    with worktree_errors.preparation_step("hook install"):
        worktree_hooks.install_hooks(workspace, name, start, start_ref=start_ref)
    if env is not None:
        with worktree_errors.preparation_step("hook verification"):
            worktree_hooks.verify_hook_files(workspace)


def fetch_commit(
    mirror: Path,
    request: RunRequest,
    url: str,
    token_source: Callable[[], str | None] | None,
) -> str:
    ref_details = (
        f"; requested refs: {', '.join(request.fetch_refs)}"
        if request.fetch_refs
        else ""
    )
    with worktree_errors.preparation_step(f"mirror fetch ({url}){ref_details}"):
        try:
            return worktree_mirror.fetch_commit(mirror, request)
        except subprocess.SubprocessError:
            # A private repository refuses the anonymous fetch. Retry over
            # https with the run's App token. With no token the fetch fails:
            # an ssh retry could follow a transfer to another owner.
            token = token_source() if token_source is not None else None
            if token is None:
                raise
            return worktree_mirror.fetch_commit(mirror, request, token)


def prepare_mirror(repository: str, url: str, stack: ExitStack) -> Path:
    mirror = worktree_mirror.mirror_path(Path.home(), repository)
    if any(p.is_symlink() for p in (mirror, *mirror.parents[:3])):
        message = "host mirror paths must not be symbolic links"
        raise Invalid(message)
    with worktree_errors.preparation_step("mirror directory"):
        mirror = runfiles.private_dir(mirror)
        stack.enter_context(runfiles.locked(mirror / "agent-mirror.lock"))
    with worktree_errors.preparation_step("mirror init"):
        worktree_mirror.configure_mirror(mirror, url)
    return mirror


def launch_branches(mirror: Path, name: str, request: RunRequest) -> list[str]:
    """Name the mirror branches this launch fetched, as the clone tracks them.

    The shared mirror also keeps refs that earlier launches asked for, so the
    run takes back only the default branch, its own refs and a review commit.
    A build also tracks its own branch, so that its pushes update the tracking
    ref. The pattern may match nothing yet, which a plain name can't do.
    """
    # fetch_commit pointed the mirror's HEAD at the default branch.
    default = worktree_git.run(mirror, "symbolic-ref", "HEAD")
    refs = [default, *map(worktree_mirror.fetched_ref, request.fetch_refs)]
    if request.commit is not None:
        refs.append("refs/heads/tbhbdev-review")
    if request.profile is Profile.BUILD:
        refs.append(f"refs/heads/agent/{name}*")
    return [ref.removeprefix("refs/heads/") for ref in refs]


def other_run_refspecs(mirror: Path, name: str, request: RunRequest) -> list[str]:
    """Exclude other runs' branches that the own-branch pattern would match.

    A build `fix` must not get `agent/fix-2` from the mirror, now or by a later
    fetch. The fetch pattern's `*` also crosses slashes but `for-each-ref`
    patterns don't, so one listing is filtered by prefix.
    """
    if request.profile is not Profile.BUILD:
        return []
    own = f"refs/heads/agent/{name}"
    listed = worktree_git.run(
        mirror, "for-each-ref", "--format=%(refname)", "refs/heads/agent/"
    ).splitlines()
    return [f"^{ref}" for ref in listed if ref != own and ref.startswith(own)]


def create(
    clone: Path,
    name: str,
    request: RunRequest,
    token_source: Callable[[], str | None] | None = None,
    *,
    hook_env: Mapping[str, str] | None = None,
) -> Path:
    check_fetch_refs(request.fetch_refs)
    host, owner, repository = repo.parts(request.repo)
    if (host, owner.lower()) != (repo.DEFAULT_GIT_HOST, repo.DEFAULT_ORG):
        message = (
            f"repository {request.repo}: agent mirrors fetch only "
            f"{repo.DEFAULT_ORG} repositories"
        )
        raise Invalid(message)
    url = f"https://github.com/{owner}/{repository}.git"
    ensure_clone_directory(clone)
    worktree = clone / ".worktrees" / f"agent-{name}"
    if worktree.parent.is_symlink():
        message = "run clone parent must not be a symbolic link"
        raise Invalid(message)
    with ExitStack() as stack:
        discard = stack.enter_context(ExitStack())
        mirror = prepare_mirror(request.repo, url, stack)
        with worktree_errors.preparation_step("clone"):
            worktree.parent.mkdir(exist_ok=True)
            if request.profile is Profile.READ:
                # A read run only gets a scratch directory beside the shared tree.
                worktree.mkdir(mode=0o700)
            else:
                worktree_clone.clone_run(mirror, worktree, url, request.profile)
        discard.callback(discard_unlaunched, worktree)
        if hook_env is not None and request.profile is not Profile.READ:
            with worktree_errors.preparation_step("hook verification"):
                worktree_hooks.verify_run_hooks(worktree, hook_env)
        commit = fetch_commit(mirror, request, url, token_source)
        if request.profile is Profile.READ:
            with worktree_errors.preparation_step("read tree"):
                worktree.joinpath("tree").symlink_to(
                    ensure_read_tree(
                        mirror,
                        commit,
                        lambda tree: worktree_clone.clone_run(
                            mirror, tree, url, Profile.READ
                        ),
                    )
                )
            discard.pop_all()
            return worktree
        prepare_hooks(worktree, name, commit, hook_env, request.start_ref)
        with worktree_errors.preparation_step("checkout"):
            # The clone copied every mirror ref, so keep only this launch's.
            for ref in worktree_git.run(
                worktree, "for-each-ref", "--format=%(refname)", "refs/remotes/origin"
            ).splitlines():
                worktree_git.run(worktree, "update-ref", "-d", ref)
            # A later `git fetch origin` then takes the same refs, no others.
            worktree_git.run(
                worktree, "remote", "set-branches", "origin",
                *launch_branches(mirror, name, request),
            )  # fmt: skip
            for refspec in other_run_refspecs(mirror, name, request):
                worktree_git.run(
                    worktree, "config", "--add", "remote.origin.fetch", refspec
                )
            worktree_git.run(
                worktree, "fetch", "--no-tags", "--no-write-fetch-head",
                "--no-recurse-submodules", "origin",
            )  # fmt: skip
            worktree_git.run(worktree, "remote", "set-head", "origin", "--auto")
            branch = (
                ("-b", f"agent/{name}")
                if request.profile is Profile.BUILD
                else ("--detach",)
            )
            worktree_git.run(worktree, "checkout", *branch, commit, "--")
        with worktree_errors.preparation_step("git metadata"):
            worktree_clone.prepare_git(worktree)
            if (
                evaluation := go_sections.evaluation(
                    request, active=go_sections.live(worktree)
                )
            ) is not None:
                _, base = evaluation
                changed = (
                    worktree_git.run(
                        worktree,
                        "diff",
                        "--name-only",
                        "-z",
                        "--no-renames",
                        f"{base}...{commit}",
                        "--",
                    ).rstrip("\0")
                    if base is not None
                    else ""
                )
                tracked = worktree_git.run(worktree, "ls-files", "-z")
                runfiles.atomic(
                    worktree / go_sections.SNAPSHOT, f"{changed}\0\0{tracked}"
                )
        if request.profile is Profile.BUILD:
            # A review never commits, so the tools its commit hooks use may differ.
            prepare_check_tools(worktree, name, hook_env)
        discard.pop_all()
    return worktree
