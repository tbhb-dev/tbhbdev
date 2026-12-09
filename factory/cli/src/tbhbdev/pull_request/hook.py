# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Check draft edits reported by a PostToolUse hook."""

import os
import sys
from pathlib import Path

from tbhbdev.identity import payload
from tbhbdev.identity.antigravity import payload as agy_payload
from tbhbdev.identity.codex import payload as codex_payload
from tbhbdev.identity.models import ANTIGRAVITY, CODEX
from tbhbdev.pull_request import draft_io as pr_draft_io
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.draft import DRAFT
from tbhbdev.support.git import in_tbhb_dev
from tbhbdev.support.hook_input import hook_cwd, read_hook_stdin
lazy from tbhbdev.support.json import JSON

AGY_EDITS = agy_payload.AGY_EDIT_TOOLS


# The exit code that makes a harness feed a PostToolUse hook's stderr to the agent.
HOOK_FEEDBACK = 2


def touched_paths(harness: str, data: JSON) -> list[str]:
    """Files a harness's PostToolUse payload says the tool call wrote."""
    inputs = payload.tool_input_of(data)
    path: object
    if harness == CODEX:
        return codex_payload.patch_paths(inputs.get("command"))
    if harness == ANTIGRAVITY:
        tool, args = agy_payload.agy_tool(data)
        path = agy_payload.agy_edit_path(args) if tool in AGY_EDITS else None
    else:
        path = inputs.get("file_path")
    return [path] if isinstance(path, str) and path else []


def hook(harness: str) -> int:
    """PostToolUse entry point: check the draft when the tool call wrote it.

    Exit 2 with the problems on stderr is what each harness feeds back to the
    agent. Any other call exits 0 without running a linter. The hook fails open:
    a crash or a missing tool prints a warning and exits 0, because a broken
    hook must never stop the agent's work.
    """
    try:
        data = read_hook_stdin()
        cwd = hook_cwd(data) or Path.cwd()
        if not in_tbhb_dev(cwd):
            return 0
        # The checks read the worktree's own schema, sections and configs.
        os.chdir(pr_tools.root(cwd))
        target = (pr_tools.root() / DRAFT).resolve()
        if not any((cwd / p).resolve() == target for p in touched_paths(harness, data)):
            return 0
        problems = pr_draft_io.load_checked(target).problems
    except (Exception, SystemExit) as exc:  # noqa: BLE001  # fail open on any crash
        print(f"pull request hook skipped: {exc}", file=sys.stderr)
        return 0
    if not problems:
        return 0
    print(f"{DRAFT} has problems. Fix them and save the file again.", file=sys.stderr)
    for line, why in problems:
        print(f"{DRAFT}:{line}: {why}", file=sys.stderr)
    return HOOK_FEEDBACK
