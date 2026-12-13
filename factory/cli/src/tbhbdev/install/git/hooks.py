"""Install and verify a clone's managed Git hooks."""

import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.gh_app.shim import agent_operation
from tbhbdev.install.git.lock import LOCK_WAIT, hooks_lock
from tbhbdev.install.git.prek import (
    find_prek,
    remove_prek_registrations,
    run_prek_checked,
)
from tbhbdev.install.git.shims import (
    has_pre_push_chain,
    install_identity_hook,
    install_pre_push_hook,
    require_pre_push_hook,
)
from tbhbdev.install.model import PROG, InstallError
from tbhbdev.install.scripts import IDENTITY_HOOKS, IDENTITY_SHIM_MARK
from tbhbdev.support.git import git, in_tbhb_dev

if TYPE_CHECKING:
    from collections.abc import Mapping


HOOKS_PATH = ("config", "--get", "core.hooksPath")


def install_git_hooks(cwd: Path | None, *, dry_run: bool) -> int:
    """Install the git hooks of the clone containing `cwd`."""
    code, out = git(
        "rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir",
        cwd=cwd,
    )  # fmt: skip
    if code != 0:
        print(f"{PROG}: not in a git work tree; skipping the git hooks")
        return 0
    top, common = (Path(line) for line in out.split("\n"))
    if not in_tbhb_dev(top):
        print(f"{PROG}: origin is not a tbhb-dev repository; skipping the git hooks")
        return 0
    _, hooks_path = git(*HOOKS_PATH, cwd=top)
    if hooks_path:
        print(
            f"{PROG}: warning: core.hooksPath is {hooks_path};"
            " not installing git hooks",
            file=sys.stderr,
        )
        return 0
    hooks = common / "hooks"
    try:
        refresh_git_hooks(top, hooks, dry_run=dry_run)
    except (InstallError, OSError) as exc:
        print(f"{PROG}: error: {exc}", file=sys.stderr)
        return 1
    return 0


def refresh_git_hooks(top: Path, hooks: Path, *, dry_run: bool) -> None:
    """Install the managed hooks while preserving an existing pre-push chain."""
    require_pre_push_hook(hooks)
    if dry_run:
        names = ", ".join(name for name, _ in IDENTITY_HOOKS)
        print(
            "would install prek's pre-commit and pre-push hooks"
            f" and the {names} identity hooks in {hooks}"
        )
        return
    prek = find_prek(top)
    hooks.mkdir(exist_ok=True)
    with hooks_lock(hooks, LOCK_WAIT):
        require_pre_push_hook(hooks)
        remove_prek_registrations(prek, top, "pre-commit", "pre-push")
        # The guard must run first and replay stdin to prek's pre-push hook.
        install = (
            "install",
            "--git-dir",
            str(hooks.parent),
            "--hook-type",
            "pre-commit",
        )
        if has_pre_push_chain(hooks):
            run_prek_checked(prek, top, *install)
        else:
            run_prek_checked(prek, top, *install, "--hook-type", "pre-push")
            install_pre_push_hook(hooks)
        for pair in IDENTITY_HOOKS:
            install_identity_hook(prek, top, hooks, pair)
    print(f"{PROG}: installed git hooks in {hooks}")


def git_hooks_problem() -> str:
    """Find a missing or ineffective hook in the directory Git actually uses."""
    code, directory = git("rev-parse", "--path-format=absolute", "--git-path", "hooks")
    if code or not directory:
        return "cannot locate Git's hooks directory"
    shims = ("pre-push", *(name for name, _ in IDENTITY_HOOKS))
    for name in (*shims, "pre-commit", "pre-push.prek"):
        hook = Path(directory) / name
        try:
            if not hook.is_file() or not os.access(hook, os.X_OK):
                return f"{hook} is missing or not executable"
            if name in shims and not IDENTITY_SHIM_MARK.search(
                hook.read_text(errors="replace")
            ):
                return f"{hook} is missing the tbhbdev hook"
        except OSError as exc:
            return f"cannot read {hook}: {exc.strerror}"
    return ""


def require_git_hooks(env: Mapping[str, str]) -> bool:
    """Refuse agent PR operations when the checkout's hooks cannot run."""
    if agent_operation(env) and (problem := git_hooks_problem()):
        print(
            f"{problem}. In a tbhb-dev clone run `{PROG}`. "
            "If core.hooksPath redirects Git, use the managed agent worktree "
            "or restore the clone's hooks directory.",
            file=sys.stderr,
        )
        return False
    return True
