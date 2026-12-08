"""Vet the text of a vault note write before the note changes."""

from contextlib import chdir
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import gitleaks_check
from tbhbdev.content_model import Refused
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.support.git import git
from tbhbdev.support.resolve import resolve

if TYPE_CHECKING:
    import argparse


COMMENT_PATH = Path(".github") / "ISSUE_COMMENT.md"


def vet(args: argparse.Namespace) -> None:
    """Refuse a title or comment body that gitleaks flags, or a body Vale flags.

    The scan is fail-closed and runs under the full public config, because the
    store gives no repository to read a visibility from. Vale runs at error level.

    Args:
        args: The parsed write command; its title and comment body are vetted.

    Raises:
        Refused: A scan found a problem or could not run. The message names rule
            IDs and line numbers, never the text.
    """
    title = getattr(args, "title", None)
    body = args.body if args.verb == "comment" else None
    texts = {"issue title": title, "issue comment": body}
    code, top = git("rev-parse", "--show-toplevel")
    root = Path(top) if code == 0 else Path.cwd()
    problems: list[tuple[int, str]] = []
    try:
        for what, text in texts.items():
            if text:
                gitleaks_check.scan_text(
                    text,
                    what,
                    root=root,
                    gitleaks=resolve("gitleaks", root, unwrapped=True),
                    visibility="PUBLIC",
                )
        if body:
            with chdir(root):
                problems = pr_prose.lint(
                    body.splitlines(),
                    1,
                    path=COMMENT_PATH,
                    drop=frozenset(),
                    vale_only=True,
                )
    except gitleaks_check.ScanRefused as exc:
        raise Refused(str(exc)) from None
    except SystemExit, OSError:
        msg = "cannot check the issue note text for secrets and prose"
        raise Refused(msg) from None
    if problems:
        findings = "".join(f"\nline {line}: {rule}" for line, rule in problems)
        msg = f"refusing issue comment: prose findings{findings}"
        raise Refused(msg)
