# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the repository's Vale rules on Markdown text."""

import json
import tempfile
from pathlib import Path
from typing import cast

from tbhbdev.support import tools

# Config Vale reads, mirrored into the temp tree by symlink.
CONFIGS = (".vale.ini", ".vale")
# A path that the ``[*.md]`` section of .vale.ini matches.
PATH = Path("text.md")


class ValeError(RuntimeError):
    """Vale or its configuration is missing or failed, so the text is unchecked."""


def errors(text: str) -> list[tuple[int, str]]:
    """Return ``(line, "Style.Rule: message")`` for each error-level alert in ``text``.

    Raises:
        ValeError: A config is missing, or Vale could not run or printed
            something other than alerts.
    """
    top = tools.root()
    for name in CONFIGS:
        if not (top / name).exists():
            message = f"missing lint config {name} in {top}"
            raise ValeError(message)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in CONFIGS:
            (work / name).symlink_to(top / name)
        (work / PATH).write_text(text)
        argv = [tools.find_tool("vale"), "--output=JSON", "--minAlertLevel=error"]
        done = tools.run([*argv, str(PATH)], cwd=work)
    try:
        alerts = cast("dict[str, list[dict[str, object]]]", json.loads(done.stdout))
        found = [
            (int(str(alert["Line"])), f"{alert['Check']}: {alert['Message']}")
            for rows in alerts.values()
            for alert in rows
        ]
    except ValueError, KeyError, TypeError, AttributeError:
        why = " ".join((done.stderr or done.stdout).split())
        message = f"vale failed (exit {done.returncode}): {why}"
        raise ValeError(message) from None
    if done.returncode not in {0, 1}:
        message = f"vale failed (exit {done.returncode})"
        raise ValeError(message)
    return found
