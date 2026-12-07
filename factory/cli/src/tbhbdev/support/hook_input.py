"""The JSON and working directory from a harness hook payload.

The repository comes from the hook payload, never from `$CLAUDE_PROJECT_DIR`
or a path relative to the hook: Claude Code and Codex send `cwd`, and
Antigravity, which runs user-level hooks in its own config directory, sends
`workspacePaths`. Without either, the process's own directory stands in.
"""

import json
import sys
from pathlib import Path
from typing import cast

type Json = dict[str, object]


def hook_cwd(data: Json) -> Path | None:
    """The directory a hook payload works in: `cwd`, else the first workspace.

    None when the payload names neither, so the caller uses its own.
    """
    cwd = data.get("cwd")
    if isinstance(cwd, str) and cwd:
        return Path(cwd)
    workspaces = data.get("workspacePaths")
    if isinstance(workspaces, list):
        # cast is a runtime no-op, so no test could tell a mutated type string.
        listed = cast("list[object]", workspaces)  # pragma: no mutate
        first = next(iter(listed), None)
        if isinstance(first, str) and first:
            return Path(first)
    return None


def read_hook_stdin() -> Json:
    """Hook JSON from stdin; an empty dict if empty, invalid or not an object."""
    try:
        data = json.loads(sys.stdin.read())
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
