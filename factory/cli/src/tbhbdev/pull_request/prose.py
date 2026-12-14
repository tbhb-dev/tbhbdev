# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Run the prose linters and synchronize missing Vale styles."""

import tempfile
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from tbhbdev.pull_request.body import Problem
from tbhbdev.pull_request import publish
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.draft import DRAFT
from tbhbdev.pull_request.prose_output import (
    CSPELL_LINE,
    RUMDL_LINE,
    lint_findings,
    parse_lines,
    parse_vale,
)
from tbhbdev.support import pr_title
from tbhbdev.support.vale import STYLES, VALE_INI, style_problem

MAX_TITLE = pr_title.MAX_TITLE
title_problems = pr_title.title_problems

# Config files each linter reads, mirrored into the temp tree by symlink.
CONFIGS = (".vale.ini", ".vale", ".cspell.jsonc", ".cspell-words.txt", ".rumdl.toml")


# The title is a commit header, so the sentence-case heading rule does not apply
# to line 1: a finding on it reads (1, "vale project.HeadingTitleCase: ...").
TITLE_ALERT = (1, "vale project.HeadingTitleCase")


LINTERS: tuple[tuple[str, tuple[str, ...], Callable[[str], list[Problem]]], ...] = (
    ("vale", ("--output=JSON",), parse_vale),
    (
        "cspell",
        ("--config", ".cspell.jsonc", "--no-summary", "--no-progress"),
        parse_lines(CSPELL_LINE, "cspell"),
    ),
    ("rumdl", ("check",), parse_lines(RUMDL_LINE, "rumdl")),
)


def scan_secrets(text: str, what: str, *, gitleaks: str | None = None) -> None:
    """Scan posted text under the full private gitleaks config.

    Callers that post outside a pull request (reviews) do not know the target
    repository's visibility, so the name rules always apply. ``gitleaks`` is
    a scanner the caller already found.
    """
    publish.scan_secrets(text, what, visibility="", gitleaks=gitleaks)


def scan_problems(text: str, first: int, what: str) -> list[Problem]:
    """Scan posted text under the full private config and return draft problems."""
    return publish.scan_problems(text, first, what)


def lint(
    rendered: Sequence[str],
    first: int,
    *,
    path: Path = DRAFT,
    drop: frozenset[tuple[int, str]] = frozenset({TITLE_ALERT}),
    vale_only: bool = False,
) -> list[Problem]:
    """Lint the title and description with the repository's own configs.

    The text goes into a temp tree with the draft's relative path and symlinks
    to the configs, so the globs in those configs match. Rendered line N is
    draft line ``first + N - 1``. ``drop`` matches a line and either a rule
    prefix or its full diagnostic.
    """
    if vale_only:
        configs = (VALE_INI, STYLES)
        linters = (("vale", ("--output=JSON", "--minAlertLevel=error"), parse_vale),)
    else:
        configs, linters = CONFIGS, LINTERS
    top = pr_tools.root()
    for name in configs:
        if not (top / name).exists():
            message = f"missing lint config {name} in {top}"
            raise SystemExit(message)
    styles = style_problem(top)
    problems: list[Problem] = []
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name in configs:
            (work / name).symlink_to(top / name)
        (work / path).parent.mkdir(parents=True, exist_ok=True)
        (work / path).write_text("\n".join(rendered) + "\n")
        for name, args, parse in linters:
            if name == "vale" and styles:
                problems.append((first, f"vale: {styles}"))
                continue
            problems.extend(
                (first + line - 1, text)
                for line, text in run_linter(
                    name, [pr_tools.find_tool(name), *args], parse, work, path
                )
                if (line, text.split(":")[0]) not in drop and (line, text) not in drop
            )
    return problems


def run_linter(
    name: str,
    argv: list[str],
    parse: Callable[[str], list[Problem]],
    work: Path,
    path: Path = DRAFT,
) -> list[Problem]:
    """Run one linter on ``path`` in ``work``; its findings, or why it failed."""
    done = pr_tools.run([*argv, str(path)], cwd=work)
    return lint_findings(name, parse, done.returncode, done.stdout, done.stderr)
