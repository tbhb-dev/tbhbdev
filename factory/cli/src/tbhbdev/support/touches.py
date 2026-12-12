"""Read the Touches line in a work brief."""

import re

_TOUCHES = re.compile(r"^Touches:(.*)$", re.MULTILINE)
_NOTE = re.compile(r"(?<!\S)(?:\([^)]*(?:\)|$)|\[[^\]]*(?:\]|$))(?!\S)")
_PATH = re.compile(r"[A-Za-z0-9._\-/@+]+(:\d+-\d+)?")


def parse_touches(brief_text: str) -> list[str]:
    """Read literal paths from the first `Touches:` line, skipping notes and globs."""
    found = _TOUCHES.search(brief_text)
    if found is None:
        msg = "brief has no line starting with 'Touches:'"
        raise ValueError(msg)
    line = found.group(1).replace("`", "").replace(",", " ")
    tokens = _NOTE.sub(" ", line).split()
    return [token for token in tokens if _PATH.fullmatch(token)]
