"""Create a standalone run clone and prepare its Git metadata."""

lazy from pathlib import Path

from tbhbdev.agent import gh_refresh
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.agent.sandbox_policy import stubs
from tbhbdev.agent.worktree import git as worktree_git


def clone_run(mirror: Path, workspace: Path, url: str, profile: Profile) -> None:
    # A copying transport avoids shared object inodes and readable alternates.
    workspace.mkdir(mode=0o700)
    worktree_git.run(
        mirror,
        "clone",
        "--no-local",
        "--no-hardlinks",
        "--no-checkout",
        "--template=",
        str(mirror),
        str(workspace),
    )
    worktree_git.run(workspace, "config", "remote.origin.pushurl", url)
    worktree_git.run(
        workspace, "config", "core.hooksPath", str(workspace / ".git" / "hooks")
    )
    if profile is Profile.BUILD:
        # Reset inherited helpers so Git uses the run's GH_CONFIG_DIR.
        helper = f"credential.https://{repo.DEFAULT_GIT_HOST}.helper"
        worktree_git.run(workspace, "config", "--add", helper, "")
        worktree_git.run(
            workspace, "config", "--add", helper, gh_refresh.credential_helper()
        )


def prepare_git(workspace: Path) -> None:
    directory = workspace / ".git"
    exclude = stubs.exclude_text()
    for name, content in (
        ("config.worktree", ""),
        ("info", {"exclude"}),
        ("info/exclude", exclude),
        ("modules", set()),
        ("commondir", ".\n"),
    ):
        entry = directory / name
        if entry.is_symlink():
            message = f"unexpected git metadata: {name}"
            raise Invalid(message)
        match content:
            case set() as allowed:
                if not entry.exists():
                    entry.mkdir()
                valid = (
                    entry.is_dir()
                    and {child.name for child in entry.iterdir()} <= allowed
                )
            case _:
                if not entry.exists():
                    entry.write_text(content)
                valid = entry.is_file() and entry.read_text() == content
        if not valid:
            message = f"unexpected git metadata: {name}"
            raise Invalid(message)
