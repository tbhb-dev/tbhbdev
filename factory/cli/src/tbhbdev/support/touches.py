"""Read the Starting points line in a work brief.

The line was called `Touches:` before it was renamed; briefs and issues that
still use the old name keep parsing.
"""

import re

LABELS = ("Starting points:", "Touches:")
_LINE = re.compile(rf"^(?:{'|'.join(map(re.escape, LABELS))})(.*)$", re.MULTILINE)
_NOTE = re.compile(r"(?<!\S)(?:\([^)]*(?:\)|$)|\[[^\]]*(?:\]|$))(?!\S)")
_PATH = re.compile(r"[A-Za-z0-9._\-/@+]+(:\d+-\d+)?")


def parse_touches(brief_text: str) -> list[str]:
    """Read literal paths from the first Starting points line.

    The old `Touches:` name is accepted. Notes and globs are skipped.
    """
    found = _LINE.search(brief_text)
    if found is None:
        msg = "brief has no line starting with 'Starting points:' or 'Touches:'"
        raise ValueError(msg)
    line = found.group(1).replace("`", "").replace(",", " ")
    tokens = _NOTE.sub(" ", line).split()
    return [token for token in tokens if _PATH.fullmatch(token)]
