"""Resolve the installed harness and check launch prerequisites."""

from __future__ import annotations

import dataclasses
import os
import sys
from pathlib import Path

from tbhbdev.alpha.agent import credentials, host_tools
from tbhbdev.alpha.agent.bundle import home
from tbhbdev.alpha.agent.model import Policy, Profile, RunPaths
from tbhbdev.alpha.agent.run_host import environment
from tbhbdev.alpha.agent.run_host.paths import planned_paths
lazy from tbhbdev.alpha.agent.run_host.state import Run


def preflight(run: Run) -> None:
    announce_access(run)
    resolve_harness(run, planned_paths(run))
    program = home.program()
    if program != "tbhbdev":
        run.files.write("log", f"run-path: tbhbdev={program}\n")
    if run.request.profile is Profile.REVIEW:
        references = next(
            c for c in run.settings.credentials if c.account == run.request.account
        )
        credentials.require_reviews_app(references)


def announce_access(run: Run) -> None:
    notice = f"unsandboxed full access authorized_by={run.request.authorized_by}"
    print(notice, file=sys.stderr)
    run.files.write("log", notice + "\n")


def resolve_harness(run: Run, paths: RunPaths) -> tuple[Policy, str]:
    bundle_bin = home.bin_dir()
    shipped = () if bundle_bin is None else (str(bundle_bin),)
    account_path = ":".join(host_tools.account_path(paths.home))
    pinned: dict[str, str] = {}
    if run.request.profile is Profile.BUILD:
        _, pinned = host_tools.pinned_check_tools(
            Path(paths.worktree), Path(paths.home)
        )
    tool_search = ":".join((*shipped, host_tools.check_tool_path(pinned, account_path)))
    value = environment.build(run.settings, run.host, run.request, paths, tool_search)
    inherited_path = ":".join((os.environ.get("PATH", os.defpath), account_path))
    search_path = ":".join(
        (*shipped, host_tools.check_tool_path(pinned, inherited_path))
    )
    executable = host_tools.resolve(
        run.request.harness.value, search_path, follow_symlinks=False
    )
    value = dataclasses.replace(value, env=value.env | {"PATH": search_path})
    return value, executable
