"""Track Markdown code fences one line at a time."""

import re

FENCE = re.compile(r" {0,3}(`{3,}|~{3,})")


def next_fence(marker: str, line: str) -> str:
    """Return the fence open after ``line``, given the one open before it.

    ``marker`` is the opening fence still open, or empty outside code. A fence
    closes only on a line holding nothing but a run of the same character at
    least as long as the opening run.
    """
    match = FENCE.match(line)
    if not marker:
        return match[1] if match else ""
    if (
        match
        and match[1][0] == marker[0]
        and len(match[1]) >= len(marker)
        and line.strip() == match[1]
    ):
        return ""
    return marker
