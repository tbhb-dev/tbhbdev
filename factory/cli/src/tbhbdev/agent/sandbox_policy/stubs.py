"""Load the pinned sandbox-runtime stub paths for Git's info/exclude."""

import json
from importlib.resources import files

REQUIRED_STUBS: tuple[str, ...] = (
    ".claude/agents",
    ".claude/commands",
)


def exclude_text() -> str:
    """Return anchored `.git/info/exclude` lines for the pinned srt release."""
    data = json.loads(
        files("tbhbdev.agent.sandbox_policy")
        .joinpath("srt_stubs.json")
        .read_text(encoding="utf-8")
    )
    paths = sorted({*data["paths"], *REQUIRED_STUBS})
    return "".join(f"/{path}\n" for path in paths)
