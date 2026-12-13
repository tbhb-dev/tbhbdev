# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the repository's Vale rules on Markdown text."""

import json
import tempfile
from pathlib import Path
from typing import cast

from tbhbdev.support import tools
lazy from tbhbdev.support.json import JSON

# Config Vale reads, mirrored into the temp tree by symlink.
CONFIGS = (".vale.ini", ".vale")
# A path that the ``[*.md]`` section of .vale.ini matches.
PATH = Path("text.md")

# Module constants, not literals in the functions: macOS file systems ignore
# case, so a mutant that changes a path's case there would pass every test.
VALE_INI = ".vale.ini"
STYLES = ".vale"
VALE_SYNC = "//:vale_sync"
BAZEL = "bazelisk"
# Vale's built-in style, which no package provides.
BUILTIN_STYLE = "Vale"
# The .vale.ini key that names styles, compared without regard to case.
BASED_ON = "BasedOnStyles"


class ValeError(RuntimeError):
    """Vale or its configuration is missing or failed, so the text is unchecked."""


class ValeUnavailableError(ValeError):
    """No Vale configuration exists in the checkout or beside the package.

    An installed wheel ships none, so outside a checkout the text cannot be
    checked. Callers that run there may warn and go on.
    """


def parse_styles(text: str) -> list[str]:
    """The styles .vale.ini's ``BasedOnStyles`` lines name, in any section."""
    named: list[str] = []
    for line in text.splitlines():
        key, _, value = line.partition("=")
        if key.strip().lower() == BASED_ON.lower():
            named += (name.strip() for name in value.split(","))
    return sorted({name for name in named if name and name != BUILTIN_STYLE})


def vale_styles(top: Path) -> list[str]:
    """Read the styles named in the repository's Vale configuration."""
    return parse_styles((top / VALE_INI).read_text())


def missing_styles(top: Path) -> list[str]:
    """The named styles with no directory under .vale/."""
    return [name for name in vale_styles(top) if not (top / STYLES / name).is_dir()]


def style_problem(top: Path) -> str | None:
    """Sync missing vale styles once; why vale can't run, or None."""
    missing = missing_styles(top)
    if not missing:
        return None
    bazel = tools.find_tool(BAZEL, cwd=top)
    target = tools.run([bazel, "query", VALE_SYNC], cwd=top)
    if target.returncode != 0 or VALE_SYNC not in target.stdout.splitlines():
        return (
            f"vale styles missing from .vale/: {', '.join(missing)}; "
            f"missing Bazel target {VALE_SYNC}"
        )
    done = tools.run([bazel, "run", VALE_SYNC], cwd=top)
    still = missing_styles(top)
    if not still:
        return None
    why = " ".join((done.stderr or done.stdout).split())
    return (
        f"vale styles missing from .vale/: {', '.join(still)}; "
        f"`{BAZEL} run {VALE_SYNC}` exited {done.returncode}: {why}"
    )


def errors(text: str) -> list[tuple[int, str]]:
    """Return ``(line, "Style.Rule: message")`` for each error-level alert in ``text``.

    Raises:
        ValeUnavailableError: Neither ``.vale.ini`` nor ``.vale`` exists in
            the working checkout or the package's own, as in an installed
            wheel.
        ValeError: A config is missing, or Vale could not run or printed
            something other than alerts.
    """
    top = tools.root()
    if not any((top / name).exists() for name in CONFIGS):
        # Run from outside a checkout: use the checkout this package is in.
        top = tools.root(Path(__file__).parent)
    present = [name for name in CONFIGS if (top / name).exists()]
    if not present:
        message = f"missing lint config {VALE_INI} in {top}"
        raise ValeUnavailableError(message)
    for name in CONFIGS:
        if name not in present:
            message = f"missing lint config {name} in {top}"
            raise ValeError(message)
    if problem := style_problem(top):
        raise ValeError(problem)
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in CONFIGS:
            (work / name).symlink_to(top / name)
        (work / PATH).write_text(text)
        vale = tools.find_tool("vale", cwd=top)
        argv = [vale, "--output=JSON", "--minAlertLevel=error"]
        done = tools.run([*argv, str(PATH)], cwd=work)
    try:
        alerts = cast("dict[str, list[JSON]]", json.loads(done.stdout))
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
