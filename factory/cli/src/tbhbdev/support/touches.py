"""Read the Touches line in a work brief."""

import re

_TOUCHES = re.compile(r"^Touches:(.*)$", re.MULTILINE)
_NOTE = re.compile(r"\([^)]*\)?|\[[^\]]*\]?")
_PATH = re.compile(r"[A-Za-z0-9._\-/@+]+(:\d+-\d+)?")


def parse_touches(brief_text: str) -> list[str]:
    """Read the paths on the first line that starts with `Touches:`."""
    found = _TOUCHES.search(brief_text)
    if found is None:
        msg = "brief has no line starting with 'Touches:'"
        raise ValueError(msg)
    line = found.group(1)
    note = _NOTE.search(line)
    if note is not None:
        msg = f"Touches line has text that is not a path: {note.group()}"
        raise ValueError(msg)
    tokens = line.replace("`", "").replace(",", " ").split()
    for token in tokens:
        if _PATH.fullmatch(token) is None:
            msg = f"Touches line has text that is not a path: {token}"
            raise ValueError(msg)
    return tokens
