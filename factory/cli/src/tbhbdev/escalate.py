"""File one escalation for the operator as a Decision or a Request issue.

An escalation must carry its evidence, a recommendation, the ask, and a note of
the decision search that found no existing answer. Two or more options make a
Decision issue (decider tbhb); no options make a Request issue (handler tbhb).
The issue is a markdown file named for its key in the issues directory, so the
same key is filed once and never twice. Nobody else is notified.
"""

import argparse
import re
from pathlib import Path

from tbhbdev import runner

_KEY = re.compile(r"[a-z0-9]+(-[a-z0-9]+)*")
_REQUIRED = ("evidence", "recommendation", "decision_search")


class RefusedError(Exception):
    """The escalation is not in the required form."""


def _parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog=prog, description="File an escalation as a Decision or Request issue."
    )
    parser.add_argument("--issues-dir", type=Path, required=True)
    parser.add_argument("--key", required=True, help="Files the item once per key.")
    parser.add_argument("--title", required=True)
    parser.add_argument("--ask", required=True)
    parser.add_argument("--evidence", default="")
    parser.add_argument("--recommendation", default="")
    parser.add_argument("--decision-search", default="")
    parser.add_argument(
        "--option", action="append", default=[], help="One option; give two or more."
    )
    parser.set_defaults(run=_file)
    return parser


def _file(args: argparse.Namespace) -> int:
    for name in _REQUIRED:
        if not getattr(args, name).strip():
            flag = name.replace("_", "-")
            message = f"refused: --{flag} is required"
            raise RefusedError(message)
    if not _KEY.fullmatch(args.key):
        message = "refused: --key must be lowercase words joined by hyphens"
        raise RefusedError(message)
    if len(args.option) == 1:
        message = "refused: one --option is not a choice; give two or more"
        raise RefusedError(message)
    if args.option:
        header = f"type: Decision\ndecider: tbhb\nkey: {args.key}"
        options = "\n## Options\n\n" + "".join(f"- {o}\n" for o in args.option)
    else:
        header = f"type: Request\nhandler: tbhb\nkey: {args.key}"
        options = ""
    body = (
        f"---\n{header}\ntitle: {args.title}\n---\n\n"
        f"## Ask\n\n{args.ask}\n\n"
        f"## Evidence\n\n{args.evidence}\n\n"
        f"## Decision search\n\n{args.decision_search}\n\n"
        f"## Recommendation\n\n{args.recommendation}\n{options}"
    )
    path = args.issues_dir / f"{args.key}.md"
    args.issues_dir.mkdir(parents=True, exist_ok=True)
    try:
        with path.open("x", encoding="utf-8") as stream:
            stream.write(body)
    except FileExistsError:
        print(f"{args.key}: already filed")
        return 0
    print(f"{args.key}: filed {path}")
    return 0


def main(argv: list[str], prog: str) -> int:
    return runner.main(_parser(prog), argv, RefusedError)
