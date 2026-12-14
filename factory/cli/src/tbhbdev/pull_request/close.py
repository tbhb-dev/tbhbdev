# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""``tbhbdev pr close`` and ``tbhbdev issue`` commands.

The close commands use the agent's own ``gh`` and GitHub account and leave a
final comment with the reason and the closer's identity. A recognized agent
session writes its ``Generated-by`` trailer. With no agent session,
``--worker-workflow ID`` lets the registered worker close with a
``Closed-by: worker/ID`` line. Both commands require an open target and one
of these identities.

Provisional, until @tbhb decides open question 11 of the review proposal:
the opened ledger tells whether the agent session opened the pull request.
The comment records the reason and notes when a different caller closes it.
A pull request with no ``Opened-by`` line, such as one opened before the line
existed, is closed only when its GitHub author is the account this ``gh`` runs
as or a bot account, such as Renovate's, and the comment records that basis. A
human's is refused. Either supported identity may close an issue with a reason.
"""

import argparse
import json
import os
import shlex
import subprocess  # nosec B404
import sys
import urllib.parse
from pathlib import Path
from textwrap import indent
from typing import TYPE_CHECKING

from tbhbdev import issue_import, issue_link, userconfig
from tbhbdev.config import loader
from tbhbdev.content import issues as content
from tbhbdev.content import vet
from tbhbdev.identity import trailers as identity_trailers
from tbhbdev.identity import worker_identity
from tbhbdev.identity.commit import grammar as identity_commit_grammar
from tbhbdev.pull_request import attribution as pr_attribution
from tbhbdev.pull_request import description as pr_description
from tbhbdev.pull_request import frontmatter as pr_frontmatter
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import metadata as pr_metadata
from tbhbdev.pull_request import opened
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.pull_request import publish as pr_publish
from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request.tools import gh

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from tbhbdev.support.json import JSON

CLOSE_COMMENT_PATH = Path(".github") / "PULL_REQUEST_CLOSE_COMMENT.md"
REASONS = {"completed": "completed", "not-planned": "not planned"}
ISSUE_TYPES = issue_import.TYPES | {"Research", "Decision", "Plan"}
RELATIONSHIP_WRITES = {
    "link-sub": content.link_sub_issue,
    "unlink-sub": content.unlink_sub_issue,
    "block": content.link_dependency,
    "unblock": content.unlink_dependency,
}


def view(kind: str, number: int, repo: str | None = None) -> JSON:
    """The ``state``, ``url`` and ``body`` of a pull request or an issue.

    A pull request also reports ``author``, ``headRefName`` and
    ``isCrossRepository``.

    Raises:
        SystemExit: gh can't read it, or it isn't open.
    """
    fields = "state,url,body"
    if kind == "pr":
        fields += ",author,headRefName,isCrossRepository"
    pin = [] if repo is None else ["--repo", f"github.com/{repo}"]
    done = gh([kind, "view", str(number), *pin, "--json", fields])
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"cannot read {kind} {number}: {why}"
        raise SystemExit(message)
    if data.get("state") != "OPEN":
        message = f"not closing {kind} {number}: it is {data.get('state')}, not OPEN"
        raise SystemExit(message)
    return data


def trailer(env: Mapping[str, str]) -> str:
    """The posting agent's ``Generated-by`` line.

    Raises:
        SystemExit: The invoker isn't an agent session, or its value is invalid.
    """
    value = pr_attribution.posting_value(env)
    if value is None:
        message = "not closing: the caller isn't a recognized agent session"
        raise SystemExit(message)
    if why := identity_commit_grammar.check_value(value):
        message = f"invalid LLM trailer: {value}: {why}"
        raise SystemExit(message)
    return f"{identity_trailers.KEY_GEN}: {value}"


def closer(env: Mapping[str, str], workflow: str | None) -> str:
    """The close trailer line for an agent session or a worker.

    A recognized agent session writes ``Generated-by`` as always. With none,
    the registered worker and WORKFLOW write ``Closed-by: worker/<WORKFLOW>``.

    Raises:
        SystemExit: Neither applies, or the config can't register a worker.
    """
    if workflow is None or pr_attribution.posting_value(env) is not None:
        return trailer(env)
    try:
        registered = loader.load_agent().worker_path
    except userconfig.ConfigError as exc:
        raise SystemExit(str(exc)) from exc
    if why := worker_identity.refusal(registered):
        message = f"not closing: --worker-workflow needs the registered worker: {why}"
        raise SystemExit(message)
    return f"Closed-by: {worker_identity.name(workflow)}"


def ref_of(url: str) -> str:
    """``owner/repo#N`` for a pull request URL."""
    found = pr_metadata.PR_URL.search(url)
    if found is None:
        message = f"cannot read a pull request from {url}"
        raise SystemExit(message)
    return f"{found[1]}#{found[2]}"


def agent_author(data: Mapping[str, object]) -> str | None:
    """The pull request's author login when it is this ``gh``'s own account."""
    author = data.get("author")
    login = author.get("login") if isinstance(author, dict) else None
    if not isinstance(login, str) or not login:
        return None
    me = gh(["api", "--hostname", "github.com", "user", "--jq", ".login"])
    return login if me.returncode == 0 and me.stdout.strip() == login else None


def bot_author(data: Mapping[str, object]) -> str | None:
    """The pull request's author login when GitHub marks the author a bot."""
    author = data.get("author")
    if not isinstance(author, dict) or author.get("is_bot") is not True:
        return None
    login = author.get("login")
    return login if isinstance(login, str) and login else None


def opener_note(data: Mapping[str, object], env: Mapping[str, str]) -> str:
    """The comment line a close by a caller other than the opener needs, or ''.

    A pull request with no ``Opened-by`` line takes the author basis instead.

    Raises:
        SystemExit: The pull request has no ``Opened-by`` line and isn't the
            agent account's, or the ledger can't be read.
    """
    if (
        pr_description.opened_line(str(data.get("body") or "")) is None
    ):  # pragma: no mutate
        login = agent_author(data)
        if login is not None:
            return (
                "Closed on the basis that its GitHub author is the agent account"
                f" {login} and it has no Opened-by line.\n\n"
            )
        login = bot_author(data)
        if login is None:
            message = "not closing: the pull request has no Opened-by line (a human's?)"
            raise SystemExit(message)
        return (
            f"Closed on the basis that its GitHub author is the bot account `{login}`"
            " and it has no Opened-by line.\n\n"
        )
    ident = opened.opener(env)
    try:
        own = ident is not None and ref_of(str(data["url"])) in opened.read_ledger(
            ident.root
        )
    except opened.LedgerError as exc:
        raise SystemExit(str(exc)) from exc
    return "" if own else "Closed by a caller other than the opener.\n\n"


def close_comment(reason: str, note: str, line: str, repo: str) -> str:
    """The final comment: a note, the reason, then the trailer.

    Run the secret rules common to all destinations and lint the prose before
    looking up the repository. The destination check also scans the full text.
    Vale reads only the note and the reason.

    Raises:
        SystemExit: The scan or Vale refuses the text, or can't run.
    """
    prose = f"{note}{reason}"
    text = f"{prose}\n\n{line}\n"
    what = "close comment"
    try:
        pr_publish.scan_secrets(text, what, visibility="PRIVATE")
    except (OSError, UnicodeError) as exc:
        message = f"cannot scan {what} for secrets"
        raise SystemExit(message) from exc
    try:
        problems = pr_prose.lint(
            prose.splitlines(),
            1,
            path=CLOSE_COMMENT_PATH,
            vale_only=True,
            drop=frozenset(),
        )
    except (OSError, SystemExit) as exc:
        message = f"refusing close comment: Vale could not run: {exc}"
        raise SystemExit(message) from exc
    if problems:
        found = "; ".join(f"line {number}: {why}" for number, why in problems)
        message = f"refusing close comment: {found}"
        raise SystemExit(message)
    try:
        api = content.resolve_client(None, repo)
        content.check_outgoing(api, text, what, repo)
    except content.Refused as exc:
        raise SystemExit(str(exc)) from exc
    return text


def run_close(argv: list[str], *, dry_run: bool) -> int:
    """Run ``gh ... close``, or print what would run; the exit code."""
    if dry_run:
        print(shlex.join(["gh", *argv]))
        return 0
    done = gh(argv)
    print(done.stdout, end="")
    print(done.stderr, end="", file=sys.stderr)
    return done.returncode


def delete_branch(data: Mapping[str, object], *, dry_run: bool) -> int:
    """Delete the head branch of a closed pull request; the exit code.

    A branch on a fork is left alone, with a note.
    """
    branch = str(data["headRefName"])
    if data["isCrossRepository"]:
        print(f"not deleting branch {branch}: it is on a fork")
        return 0
    ref = urllib.parse.quote(branch)
    path = f"repos/{ref_of(str(data['url'])).split('#')[0]}/git/refs/heads/{ref}"
    words = ["api", "-X", "DELETE", path]
    if dry_run:
        print(f"would delete branch {branch}: {shlex.join(['gh', *words])}")
        return 0
    done = gh(words)
    print(done.stderr, end="", file=sys.stderr)
    return done.returncode


def check_dependents(data: Mapping[str, object]) -> None:
    """Refuse when open pull requests target the head branch about to go.

    A branch on a fork isn't deleted, so it isn't checked.

    Raises:
        SystemExit: Open pull requests target the branch, or gh can't say.
    """
    if data["isCrossRepository"]:
        return
    branch = str(data["headRefName"])
    repo = ref_of(str(data["url"])).split("#")[0]
    words = ["pr", "list", "--repo", repo, "--base", branch, "--state", "open"]
    done = gh([*words, "--json", "number"])
    found = pr_github.gh_data(done)
    numbers: list[int] = []
    if isinstance(found, list):
        items: list[object] = found
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get("number"), int):
                # Any non-list value sends this to the refusal below, so
                # None and "" are equivalent here.
                found = None  # pragma: no mutate
                break
            numbers.append(item["number"])
    if not isinstance(found, list):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"not closing: cannot list open PRs targeting {branch}: {why}"
        raise SystemExit(message)
    if numbers:
        refs = ", ".join(f"#{number}" for number in sorted(numbers))
        message = f"not closing: open PRs target branch {branch}: {refs}"
        raise SystemExit(message)


def non_blank(text: str) -> str:
    """The text as given, unless it is empty or only whitespace.

    Raises:
        argparse.ArgumentTypeError: The text is blank.
    """
    if not text.strip():
        message = "must not be blank"
        raise argparse.ArgumentTypeError(message)
    return text


def issue_ref(ref: tuple[str, int], default_repo: str) -> content.IssueRef:
    """Resolve a parsed reference against the command's default repository."""
    repo, number = ref
    owner, name = (repo or default_repo).split("/")
    return content.IssueRef(owner, name, number)


def issue_number(text: str) -> int:
    """A positive issue number, written N or #N."""
    digits = text.removeprefix("#")
    if not digits.isdecimal() or int(digits) < 1:
        message = "expected N or #N"
        raise argparse.ArgumentTypeError(message)
    return int(digits)


def issue_repository(text: str) -> str:
    if not pr_metadata.NAME_WITH_OWNER.fullmatch(text):
        message = "expected owner/repo"
        raise argparse.ArgumentTypeError(message)
    return text


RELATIONSHIP_KEYS = frozenset({"parent", "blocked_by", "relates_to"})


def validate_issue(args: argparse.Namespace, body: str) -> None:
    if args.type in {"Task", "Epic"} and args.parent is None:
        msg = f"Refused issue: {args.type} requires a parent (count 0)"
        raise content.Refused(msg)
    title: str = " ".join(args.title.splitlines())
    if args.type.casefold() == "change" or body.lstrip().startswith(("#", "---\n")):
        validate_markdown_issue(args, title, body)
    else:
        validate_staged_issue(args, title, body)


def validate_markdown_issue(args: argparse.Namespace, title: str, body: str) -> None:
    issue_type = args.type
    kind = issue_type.casefold()
    if kind not in vet.WORK_VARIANTS:
        print(f"no schema check for type {issue_type}", file=sys.stderr)
        return
    try:
        meta, text = pr_frontmatter.parse_frontmatter(body.replace("\r\n", "\n"))
    except pr_frontmatter.FrontmatterError as exc:
        message = f"Refused frontmatter: {exc}"
        raise content.Refused(message) from exc
    if meta is not None and not isinstance(meta, dict):
        message = "Refused frontmatter: must be a mapping"
        raise content.Refused(message)
    draft = text if text.lstrip().startswith("# ") else f"# {title}\n\n{text}"
    # Relationship keys alone are links for the filer, not metadata to vet.
    # Typed frontmatter is vetted whole: Task and Epic schemas require parent,
    # which filing takes from --parent when the frontmatter leaves it out.
    typed = meta if meta and not meta.keys() <= RELATIONSHIP_KEYS else None
    if typed is not None and args.parent and "parent" not in typed:
        typed = {**typed, "parent": f"{args.parent[0] or args.repo}#{args.parent[1]}"}
    if findings := vet.lint(draft, kind, metadata=typed).refusals:
        raise content.Refused("\n".join(map(vet.format_refusal, findings)))


def validate_staged_issue(args: argparse.Namespace, title: str, body: str) -> None:
    if args.type not in issue_import.TYPES:
        print(f"no schema check for type {args.type}", file=sys.stderr)
        return
    source = f"### issue\ntype: {args.type}\ntitle: {title}\n"
    skipped = ()
    if parent := args.parent:
        source += f"parent: {parent[0] or args.repo}#{parent[1]}\n"
        # Import checks can only resolve local blocks.
        skipped = ("unknown parent target", f"{args.type} requires a parent of type ")
    blocks, findings = issue_import.read(source + indent(body, " "))
    checked = issue_import.check(blocks)
    findings.extend(f for f in checked if not f.rule.startswith(skipped))
    if findings:
        message = "\n".join(f"Refused {finding}" for finding in findings)
        raise content.Refused(message)


def add_creation_arguments(creating: argparse.ArgumentParser) -> None:
    creating.add_argument(
        "--repo", required=True, type=issue_repository, metavar="OWNER/REPO"
    )
    creating.add_argument("--type", required=True, choices=sorted(ISSUE_TYPES))
    creating.add_argument("--title", required=True)
    creating.add_argument("--body-file", required=True, type=Path, metavar="FILE")
    creating.add_argument("--label", action="append", default=[])
    creating.add_argument(
        "--parent", type=issue_link.local_reference, metavar=issue_link.REFERENCE
    )
    creating.add_argument(
        "--blocked-by",
        action="append",
        default=[],
        type=issue_link.local_reference,
        metavar=issue_link.REFERENCE,
        help="Repeat to record more blockers.",
    )
    creating.add_argument("--reason", type=non_blank)
    creating.add_argument("--dry-run", action="store_true")


def relationship_edges(
    args: argparse.Namespace,
) -> list[tuple[str, tuple[str, int], tuple[str, int]]]:
    """Normalize the verb and direction of each edge a relationship command writes."""
    verb = args.verb
    first, second = args.first, args.second
    if args.blocking is not None:
        first, second = args.blocking, first
    if verb == "link" and args.parent is not None:
        return [("unlink-sub" if args.remove else "link-sub", args.parent, first)]
    if verb == "link":
        if args.duplicate_of is not None:
            return [("duplicate", first, args.duplicate_of)]
        verb = "unblock" if args.remove else "block"
        return [(verb, first, blocker) for blocker in args.blockers]
    return [(verb, first, second)]


def write_relationship(args: argparse.Namespace) -> int:
    """Send each relationship write to content."""
    for verb, first, second in relationship_edges(args):
        repo = pr_repository.origin_repository() if "" in (first[0], second[0]) else ""
        refs = issue_ref(first, repo), issue_ref(second, repo)
        if status := write_edge(args, verb, refs):
            return status
    return 0


def write_edge(
    args: argparse.Namespace, verb: str, refs: tuple[content.IssueRef, content.IssueRef]
) -> int:
    """Send one relationship write to content."""
    first_ref, second_ref = refs
    try:
        if verb == "duplicate":
            edge = content.write_duplicate(
                first_ref, second_ref, remove=args.remove, dry_run=args.dry_run
            )
            result = None
        else:
            result = RELATIONSHIP_WRITES[verb](
                first_ref, second_ref, caller="tbhbdev issue", dry_run=args.dry_run
            )
            edge = (
                content.Edge.between(content.EdgeKind.PARENT, second_ref, first_ref)
                if verb.endswith("-sub")
                else content.Edge.between(
                    content.EdgeKind.BLOCKER, first_ref, second_ref
                )
            )
    except subprocess.CalledProcessError as exc:
        print(exc.stderr, end="", file=sys.stderr)
        return exc.returncode
    except (content.Refused, RuntimeError) as exc:
        print(exc, file=sys.stderr)
        return 1
    if result is not None:
        print(json.dumps(result))
    elif args.verb == "link":
        print(
            json.dumps(
                {
                    "issue": edge.issue.issue_id,
                    "target": edge.target.issue_id,
                    "forward": edge.forward,
                    "reverse": edge.reverse,
                }
            )
        )
    return 0


def build_parser(prog: str | None = None) -> argparse.ArgumentParser:
    """The command line."""
    parser = argparse.ArgumentParser(
        prog=prog, description="Close a PR or manage issues."
    )
    sub = parser.add_subparsers(dest="kind", required=True)
    for kind in ("pr", "issue"):
        suffix = f" {kind}"
        kind_prog = parser.prog.removesuffix(suffix) + suffix
        one = sub.add_parser(kind, prog=kind_prog).add_subparsers(
            dest="verb", required=True
        )
        closing = one.add_parser("close")
        closing.add_argument("number", type=issue_number if kind == "issue" else int)
        closing.add_argument("--dry-run", action="store_true")
        closing.add_argument(
            "--worker-workflow",
            type=worker_identity.workflow,
            metavar="ID",
            help="with no agent session, close as worker/ID: the caller must "
            "descend from the executable in the config's [agent.worker] table",
        )
        if kind == "pr":
            closing.add_argument("--reason", required=True, type=non_blank)
            closing.add_argument("--delete-branch", action="store_true")
        else:
            closing.add_argument("--reason", required=True, choices=sorted(REASONS))
            closing.add_argument("--comment", type=non_blank)
            closing.add_argument("--repo", type=issue_repository, metavar="OWNER/REPO")
            issue_link.add_arguments(one.add_parser)
    return parser


def main(
    argv: Sequence[str] | None = None,
    prog: str | None = None,
    env: Mapping[str, str] | None = None,
) -> int:
    """Run the close or issue write the arguments name."""
    args = build_parser(prog).parse_args(argv)
    if args.verb != "close":
        return write_relationship(args)
    env = os.environ if env is None else env
    line = closer(env, args.worker_workflow)
    repo = getattr(args, "repo", None) or pr_repository.origin_repository()
    if args.kind == "pr":
        data = view("pr", args.number, repo)
        text = close_comment(args.reason, opener_note(data, env), line, repo)
        if args.delete_branch:
            check_dependents(data)
        words = ["pr", "close", str(args.number), "--repo", f"github.com/{repo}"]
        words += ["--comment", text]
    else:
        data = view("issue", args.number, repo)
        text = close_comment(args.comment or "Closed.", "", line, repo)
        reason = REASONS[args.reason]
        words = ["issue", "close", str(args.number), "--repo", f"github.com/{repo}"]
        words += ["--reason", reason]
        words += ["--comment", text]
    code = run_close(words, dry_run=args.dry_run)
    if args.kind == "pr" and args.delete_branch and code == 0:
        return delete_branch(data, dry_run=args.dry_run)
    return code
