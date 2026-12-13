"""Move Starting points: lines before ## Context to the end of ## Context."""

import contextlib
import re
import sys
from pathlib import Path
from typing import cast

from tbhbdev.content import issues as content
from tbhbdev.content.issue import journal as issue_journal
from tbhbdev.content.issue_client import GitHubClient, SubprocessError
from tbhbdev.content.issue_client import audit as _audit
from tbhbdev.content.issue_client import visibility as _visibility
from tbhbdev.content.issues import IssueRef
from tbhbdev.content.model import render_issue_body, split_issue_record
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.pull_request.body import fence_flags
from tbhbdev.support.exit_codes import EXIT_ERROR, EXIT_FAILURE, EXIT_OK, EXIT_USAGE
from tbhbdev.support.tools import root
from tbhbdev.support.touches import LABELS
lazy from tbhbdev.support.json import Json

_ISSUE_BODY = Path(".github/ISSUE_BODY.md")
_REFERENCE = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)#(?P<number>[1-9][0-9]*)")
_REPO = re.compile(r"(?P<owner>[\w.-]+)/(?P<repo>[\w.-]+)")
_USER_CONTENT_EDITS = (
    "query($owner: String!, $repo: String!, $number: Int!) { "
    "repository(owner: $owner, name: $repo) { issue(number: $number) { "
    "userContentEdits(first: 100) { nodes { editor { login __typename } } } } } }"
)


class _UsageError(Exception):
    """Invalid command-line usage."""


def _find_touches_and_context(lines: list[str]) -> tuple[int, int, int] | None:
    flags, _ = fence_flags(lines)
    ctx_start: int | None = None
    t_idx: int | None = None
    c_end = len(lines)
    for i, (ln, in_fence) in enumerate(zip(lines, flags, strict=True)):
        if in_fence:
            continue
        if ln.startswith("## ") and ctx_start is not None:
            c_end = i
            break
        if ln.startswith("## ") and ln[3:].strip().casefold() == "context":
            ctx_start = i
        elif ctx_start is None and t_idx is None and ln.startswith(LABELS):
            t_idx = i
    if ctx_start is None or t_idx is None:
        return None
    return t_idx, ctx_start, c_end


def _move_touches_body(body: str) -> str:
    """Move a Starting points: (or old Touches:) line to the end of ## Context."""
    prose, record = split_issue_record(body)
    lines = prose.splitlines()
    found = _find_touches_and_context(lines)
    if found is None:
        return body
    t_idx, ctx_start, c_end = found
    t_line, rem = lines.pop(t_idx), 1
    if t_idx < len(lines) and not lines[t_idx] and (t_idx == 0 or not lines[t_idx - 1]):
        del lines[t_idx]
        rem += 1
    ctx_start, c_end = ctx_start - rem, c_end - rem
    end = c_end
    while end > ctx_start + 1 and not lines[end - 1]:
        end -= 1
    lines[end:c_end] = ["", t_line, *([""] if c_end < len(lines) else [])]
    out = "\n".join(lines).rstrip("\r\n") + ("\n" if prose.endswith("\n") else "")
    return render_issue_body(out, record) if record is not None else out


def _editor_login(node: object) -> str | None:
    ed = node.get("editor") if isinstance(node, dict) else None
    if not isinstance(ed, dict):
        return "unknown"
    login = str(ed.get("login") or "unknown")
    if ed.get("__typename") == "Bot" or login.endswith("[bot]"):
        return None
    return login


def _human_editors(api: GitHubClient, ref: IssueRef) -> list[str]:
    v: Json = {"owner": ref.owner, "repo": ref.repo, "number": ref.number}
    cur: object = api.graphql(_USER_CONTENT_EDITS, v).get("data")
    for key in ("repository", "issue", "userContentEdits", "nodes"):
        cur = cur.get(key) if isinstance(cur, dict) else None
    if not isinstance(cur, list):
        return []
    logins = (_editor_login(node) for node in cast("list[object]", cur))
    return list(dict.fromkeys(login for login in logins if login is not None))


def _resolve_targets(api: GitHubClient, targets: list[str]) -> list[IssueRef]:
    refs: list[IssueRef] = []
    for t in targets:
        if m := _REFERENCE.fullmatch(t):
            refs.append(IssueRef(m["owner"], m["repo"], int(m["number"])))
        elif m := _REPO.fullmatch(t):
            o, r, page = m["owner"], m["repo"], 1
            q = f"/repos/{o}/{r}/issues?state=open&per_page=100&page="
            while isinstance(raw := api.rest("GET", f"{q}{page}"), list) and raw:
                refs.extend(
                    IssueRef(o, r, cast("int", x["number"]))
                    for x in raw
                    if "pull_request" not in x
                )
                page += 1
        else:
            msg = f"invalid target {t!r}; expected owner/repo or owner/repo#N"
            raise _UsageError(msg)
    return refs


def _patch_body(
    api: GitHubClient, ref: IssueRef, current: Json, new_body: str, *, dry_run: bool
) -> None:
    repo = f"{ref.owner}/{ref.repo}"
    content.check_text(api, new_body, "issue body", _visibility(api, repo), repo=repo)
    with contextlib.chdir(root()):
        problems = pr_prose.lint(
            new_body.splitlines(),
            1,
            path=_ISSUE_BODY,
            drop=frozenset(),
            vale_only=True,
        )
    if problems:
        lines = [f"line {n}: {rule}" for n, rule in problems]
        raise content.Refused("\n".join(["issue body", *lines]))
    if dry_run:
        return
    latest = api.rest("GET", ref.path)
    keys = ("version", "updated_at", "body")
    if tuple(latest.get(k) for k in keys) != tuple(current.get(k) for k in keys):
        msg = f"stale revision for {ref.issue_id}: issue changed before write"
        raise issue_journal.JournalConflict(msg)
    api.rest("PATCH", ref.path, {"body": new_body})
    _audit(ref, "edit_issue", "pass", caller="tbhbdev issue")


def run(targets: list[str], *, dry_run: bool, prog: str) -> int:
    """Move Starting points: lines before ## Context on the given issue targets."""
    api = GitHubClient()
    try:
        for ref in _resolve_targets(api, targets):
            cur = api.rest("GET", ref.path)
            if editors := _human_editors(api, ref):
                print(f"Skipped {ref.issue_id}: edited by {', '.join(editors)}")
                continue
            raw_body = str(cur.get("body") or "")
            if (new_body := _move_touches_body(raw_body)) == raw_body:
                print(f"Unchanged {ref.issue_id}")
                continue
            _patch_body(api, ref, cur, new_body, dry_run=dry_run)
            print(f"{'Would update' if dry_run else 'Updated'} {ref.issue_id}")
    except _UsageError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except (content.Refused, issue_journal.JournalConflict) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_FAILURE
    except (OSError, RuntimeError, TypeError, ValueError, SubprocessError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK
