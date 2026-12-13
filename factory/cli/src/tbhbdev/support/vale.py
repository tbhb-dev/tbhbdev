# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the repository's Vale rules on Markdown text."""

import hashlib
import json
import shutil
import tempfile
from pathlib import Path
from typing import cast

from tbhbdev.support import tools
from tbhbdev.support.base_dirs import load_base_dirs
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
MODULE = "MODULE.bazel"
BAZEL = "bazelisk"
# The configuration the wheel carries: the .vale.ini, the mise pin file and the
# styles the repository keeps, as symlinks to the files they mirror. A copy
# under the data home serves as a writable root, since style packages sync there.
PACKAGED = Path(__file__).parent / "vale_root"
PACKAGED_INI = "vale.ini"
PACKAGED_STYLES = "styles"
PACKAGED_PINS = "mise.toml"
COPY = Path("tbhbdev") / "vale"
# Vale's built-in style, which no package provides.
BUILTIN_STYLE = "Vale"
# The .vale.ini key that names styles, compared without regard to case.
BASED_ON = "BasedOnStyles"


class ValeError(RuntimeError):
    """Vale or its configuration is missing or failed, so the text is unchecked."""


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
    if not (top / MODULE).exists():
        return _sync_problem(top)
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


def _sync_problem(top: Path) -> str | None:
    """Fetch the style packages with Vale itself; why that failed, or None."""
    vale = tools.find_tool("vale", cwd=top)
    done = tools.run([vale, "sync"], cwd=top)
    still = missing_styles(top)
    if not still:
        return None
    why = " ".join((done.stderr or done.stdout).split())
    return (
        f"vale styles missing from .vale/: {', '.join(still)}; "
        f"`vale sync` exited {done.returncode}: {why}"
    )


def installed_root() -> Path:
    """A writable copy of the packaged configuration, one per configuration.

    The copy's directory name carries a digest of the packaged ini, pins, and
    bundled styles and vocabulary, so a wheel that changes any of them gets a
    fresh tree and syncs its packages again instead of reusing the files an older
    wheel wrote.
    """
    digest = hashlib.sha256()
    for name in (PACKAGED_INI, PACKAGED_PINS):
        digest.update((PACKAGED / name).read_bytes())
    styles = PACKAGED / PACKAGED_STYLES
    for path in sorted(styles.rglob("*")):
        if path.is_file():
            digest.update(path.relative_to(styles).as_posix().encode() + b"\0")
            digest.update(path.read_bytes())
    parent = load_base_dirs().data_home / COPY
    copy = parent / digest.hexdigest()[:16]
    if copy.exists():
        return copy
    # Build and sync the tree beside its final name and rename it into place, so
    # a concurrent command never reads a half-written configuration.
    parent.mkdir(parents=True, exist_ok=True)
    build = Path(tempfile.mkdtemp(dir=parent, prefix=f"{copy.name}."))
    try:
        shutil.copytree(PACKAGED / PACKAGED_STYLES, build / STYLES)
        shutil.copyfile(PACKAGED / PACKAGED_INI, build / VALE_INI)
        shutil.copyfile(PACKAGED / PACKAGED_PINS, build / PACKAGED_PINS)
        # Sync the style packages before publishing, so no command sees the
        # tree without them.
        if problem := style_problem(build):
            raise ValeError(problem)
        try:
            build.replace(copy)
        except OSError:
            # A concurrent command renamed its identical tree first.
            if not copy.exists():
                raise
    finally:
        shutil.rmtree(build, ignore_errors=True)
    return copy


def config_root() -> Path:
    """The one checkout whose config, styles and tool pins Vale uses.

    The working checkout wins when it holds any Vale config, so a half-present
    one is refused rather than skipped. Otherwise the configuration the wheel
    carries serves, so an installed CLI checks text from any working directory.
    """
    top = tools.root()
    if any((top / name).exists() for name in CONFIGS):
        return top
    return installed_root()


def errors(text: str) -> list[tuple[int, str]]:
    """Return ``(line, "Style.Rule: message")`` for each error-level alert in ``text``.

    Raises:
        ValeError: A config is missing, or Vale could not run or printed
            something other than alerts.
    """
    top = config_root()
    for name in CONFIGS:
        if not (top / name).exists():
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
