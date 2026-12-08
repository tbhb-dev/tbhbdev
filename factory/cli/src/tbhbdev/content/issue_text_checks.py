"""Check issue text that needs no client: private paths and Vale errors."""

import re
from html import unescape
from urllib.parse import unquote

from tbhbdev.content_model import Refused
from tbhbdev.support.vale import ValeError
from tbhbdev.support.vale import errors as vale_errors

# Free text that readers see; titles, labels and field values are short names.
_PROSE_TEXTS = frozenset({"issue body", "issue comment"})
_PRIVATE_PATH = re.compile(
    r"(?<![\w.-])(?:(?:Decisions|Reports|Designs|Plans|Issues)[\\/]"
    r"|(?:\.bazel_env|\.local[\\/](?:bin|share[\\/](?:mise|tbhbdev)"
    r"|state[\\/](?:tbhbdev|tbhb)))(?![\w.-]))"
)


def check(text: str, what: str, visibility: str) -> None:
    """Raise Refused for a private path outside a private repository or a Vale error.

    The message names the line and rule of each finding, never the text.
    """
    if visibility != "PRIVATE" and _PRIVATE_PATH.search(unquote(unescape(text))):
        message = (
            f"refusing {what}: private path. Keep the draft for a private destination."
        )
        raise Refused(message)
    if what not in _PROSE_TEXTS:
        return
    try:
        findings = vale_errors(text)
    except ValeError, OSError:
        message = f"cannot check {what} for prose"
        raise Refused(message) from None
    if findings:
        lines = "".join(f"\nline {line}: vale {rule}" for line, rule in findings)
        message = f"refusing {what}: Vale errors{lines}"
        raise Refused(message)
