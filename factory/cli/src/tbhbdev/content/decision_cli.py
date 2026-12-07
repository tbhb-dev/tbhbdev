"""CLI subcommands for decision propose, answer, and record."""

import argparse
import json
import sys
from argparse import ArgumentTypeError

from tbhbdev.content import decision_writes, issue_read, issue_read_snapshot
from tbhbdev.content import issues as content
from tbhbdev.content.issue_client import IssueRef, SubprocessError
from tbhbdev.userconfig import ConfigError


def _non_blank(raw: str) -> str:
    if not raw.strip():
        msg = "blank"
        raise ArgumentTypeError(msg)
    return raw


def _build_parser(prog: str) -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog=f"{prog} decision")
    sub = parser.add_subparsers(dest="decision_verb", required=True)

    propose = sub.add_parser("propose", help="Propose a Decision issue.")
    propose.add_argument("--repo", required=True, type=_non_blank)
    propose.add_argument("--private-repo", type=_non_blank, default=None)
    propose.add_argument("--title", required=True, type=_non_blank)
    propose.add_argument("--question", required=True, type=_non_blank)
    propose.add_argument("--option", action="append", default=[])
    propose.add_argument("--recommendation", default=None)
    propose.add_argument("--undo", default="")
    propose.add_argument("--decider", default="Operator")
    propose.add_argument("--cites", action="append", default=[])
    propose.add_argument("--amends", action="append", default=[])
    propose.add_argument("--supersedes", action="append", default=[])
    propose.add_argument("--resolves", action="append", default=[])
    propose.add_argument("--scope", action="append", default=[])
    propose.add_argument("--label", action="append", default=[])
    propose.add_argument("--question-id", default=None)
    propose.add_argument("--snapshot-repo", action="append", default=[])

    answer = sub.add_parser("answer", help="Answer a proposed Decision issue once.")
    answer.add_argument("issue", type=_non_blank)
    answer.add_argument("--choice", required=True, type=_non_blank)
    answer.add_argument("--undo", default=None)

    record = sub.add_parser("record", help="Record an answered Decision issue.")
    record.add_argument("issue", type=_non_blank)
    record.add_argument("--pr", default=None)
    record.add_argument("--undo", default=None)

    for cmd in (propose, answer, record):
        cmd.add_argument("--dry-run", action="store_true")
        cmd.add_argument("--json", action="store_true")
    return parser


def _snapshot_inputs(
    args: argparse.Namespace,
) -> tuple[list[content.Json], dict[str, str]]:
    if not (args.cites or args.amends or args.supersedes or args.snapshot_repo):
        return [], {}
    repos = args.snapshot_repo or [
        args.repo,
        *([args.private_repo] if args.private_repo else []),
    ]
    snapshot = issue_read_snapshot.snapshot_store(repos).run_snapshot(offline=True)
    rows = list(snapshot.rows["issue"])
    vis = {
        str(row["repo"]): str(row.get("visibility") or "")
        for row in snapshot.rows.get("repository", [])
        if row.get("repo")
    }
    return rows, vis


def _require_ref(raw: str) -> IssueRef:
    ref = issue_read.qualified_ref(raw)
    if ref is None:
        msg = f"expected owner/repo#N, got {raw!r}"
        raise ValueError(msg)
    return ref


def main(argv: list[str], prog: str) -> int:
    """Run decision propose, answer, or record."""
    args = _build_parser(prog).parse_args(argv)
    try:
        if args.decision_verb == "propose":
            rows, vis = _snapshot_inputs(args)
            spec = decision_writes.ProposalSpec(
                private_repo=args.private_repo,
                options=args.option,
                recommendation=args.recommendation,
                undo=args.undo,
                decider=args.decider,
                cites=args.cites,
                amends=args.amends,
                supersedes=args.supersedes,
                resolves=args.resolves,
                scope=args.scope,
                labels=args.label,
                question_id=args.question_id,
                snapshot_rows=rows,
                repo_visibilities=vis,
            )
            ctx = content.TransitionContext(dry_run=args.dry_run)
            result = content.propose_decision(
                (args.repo, args.title, args.question), spec=spec, ctx=ctx
            )
        else:
            ref = _require_ref(args.issue)
            ctx = content.TransitionContext(dry_run=args.dry_run)
            if args.decision_verb == "answer":
                result = content.answer_decision(
                    ref, args.choice, undo=args.undo, ctx=ctx
                )
            else:
                result = content.record_decision(
                    ref, record_pr=args.pr, undo=args.undo, ctx=ctx
                )
    except (content.Refused, ConfigError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=None if args.json else 2))
    return 0
