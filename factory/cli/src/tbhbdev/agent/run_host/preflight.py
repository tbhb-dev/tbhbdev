"""Resolve the installed harness and check launch prerequisites."""

import dataclasses
import sys
from pathlib import Path

from tbhbdev.agent import credentials
from tbhbdev.agent import host_tools as agent_host_tools
from tbhbdev.agent.bundle import home
from tbhbdev.agent.model import Policy, Profile, RunPaths
from tbhbdev.agent.run_host import environment
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.agent.run_host.state import GIT_TRACE_FILE
from tbhbdev.bazel import bazel_launchers
from tbhbdev.support import host_tools
lazy from tbhbdev.agent.run_host.state import Run


def preflight(run: Run) -> None:
    announce_access(run)
    resolve_harness(run, planned_paths(run))
    program = home.program()
    if program != "tbhbdev":
        run.files.write("log", f"run-path: tbhbdev={program}\n")
    if run.request.profile is Profile.REVIEW:
        check_posting(run)


def check_posting(run: Run) -> None:
    """Refuse a review that this host couldn't post."""
    references = next(
        c for c in run.settings.credentials if c.account == run.request.account
    )
    credentials.require_reviews_app(references)
    agent_host_tools.account_tool("gitleaks")


def announce_access(run: Run) -> None:
    notice = f"unsandboxed full access authorized_by={run.request.authorized_by}"
    print(notice, file=sys.stderr)
    run.files.write("log", notice + "\n")


def resolve_harness(
    run: Run, paths: RunPaths, *, install: bool = True
) -> tuple[Policy, str]:
    bundle_bin = home.bin_dir()
    shipped = () if bundle_bin is None else (str(bundle_bin),)
    account_path = ":".join(host_tools.account_path(paths.home))
    worktree = Path(paths.worktree)
    pinned: dict[str, str] = {}
    # The checkout does not exist yet when the workspace plans its paths.
    if (worktree / "mise.toml").exists():
        if install:
            agent_host_tools.install_pins(worktree, Path(paths.home))
        _, pinned = agent_host_tools.pinned_check_tools(worktree, Path(paths.home))
    tool_search = ":".join(
        (*shipped, agent_host_tools.check_tool_path(pinned, account_path))
    )
    search_path = agent_host_tools.harness_path(account_path, shipped, pinned)
    # The launchers go first, so a run's Bazel calls report their invocation.
    launchers = bazel_launchers.install(
        Path(paths.tmpdir), search_path, environment.program(run.host, paths.home)
    )
    if launchers is not None:
        tool_search = f"{launchers}:{tool_search}"
        search_path = f"{launchers}:{search_path}"
    value = environment.build(run.settings, run.host, run.request, paths, tool_search)
    executable = host_tools.resolve(
        run.request.harness.value, search_path, follow_symlinks=False
    )
    env = value.env | {"PATH": search_path}
    if run.request.profile is Profile.BUILD:
        # Trace2 includes raw arguments, so keep it in the private run directory.
        env["GIT_TRACE2_EVENT"] = str(run.tmpdir / GIT_TRACE_FILE)
    value = dataclasses.replace(value, env=env)
    return value, executable
