"""What an alpha hook payload says: its directory, its JSON and its origin.

Every harness hook that `tbhbdev install` writes is user-level, so it
fires in every repository the harness works in. Each one first asks
`in_tbhb_dev` whether the repository it runs for has a GitHub `tbhb-dev`
origin, and exits 0 with no output when it doesn't.

The repository comes from the hook payload, never from `$CLAUDE_PROJECT_DIR`
or a path relative to the hook: Claude Code and Codex send `cwd`, and
Antigravity, which runs user-level hooks in its own config directory, sends
`workspacePaths`. Without either, the process's own directory stands in.
"""

import json
import sys
from pathlib import Path
from typing import cast

from tbhbdev.repo.location import git, is_tbhb_dev_url

type Json = dict[str, object]


def in_tbhb_dev(cwd: Path | None = None) -> bool:
    """Whether `cwd` is in a repository whose origin is a tbhb-dev repository."""
    code, url = git("remote", "get-url", "--push", "origin", cwd=cwd)
    return code == 0 and is_tbhb_dev_url(url)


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
