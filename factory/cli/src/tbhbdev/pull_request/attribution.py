# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read pull request attribution from Git, GitHub, and the session."""

import re
import sys
from dataclasses import replace
from typing import TYPE_CHECKING, cast

from tbhbdev.identity import attribution, models
from tbhbdev.identity.commit import grammar
from tbhbdev.identity.sessions import load_record
from tbhbdev.identity.trailers import (
    PARTS,
    format_value,
    identity_key,
    llm_trailers,
    trailer_agent,
)
from tbhbdev.pull_request import opened
from tbhbdev.pull_request.attribution_schema import vet_inputs, vet_rendered
from tbhbdev.support.model import MANAGED_RUN_ENV

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

    from tbhbdev.pull_request.draft import Checked
from tbhbdev.pull_request import github as pr_github
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.pull_request.body import fence_flags
from tbhbdev.pull_request.description import (
    ISSUE_KEY,
    OPENED_KEY,
    body_of,
    commit_messages,
    note_line,
    opened_line,
    trailer_lines,
)
from tbhbdev.pull_request.description import (
    description as format_description,
)
from tbhbdev.pull_request.metadata import valid_issue_reference
from tbhbdev.pull_request.tools import GH, GIT

# The subject of a merge of main, as size_gate_data/pr-size.sh reads it.
MERGES_MAIN = re.compile(
    r"Merge (remote-tracking )?(branch )?'(origin/)?main'"
    r"|[a-z]+(\([^)]*\))?: (merge (origin/)?main|bring main into)( |$)"
)


def _base_ref(name: str) -> str | None:
    """The full ref of branch NAME: its remote branch if it exists, else local.

    Full ref names keep a tag named origin/NAME out. None when neither exists.
    """
    for ref in (f"refs/remotes/origin/{name}", f"refs/heads/{name}"):
        code, _ = pr_tools.git("rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}")
        if code == 0:
            return ref
    return None


def _merged_mains(main: str) -> list[str]:
    """The commits newer than MAIN that this branch merged as main."""
    _, out = pr_tools.git(
        "log", "--first-parent", "--merges", "--format=%P %s", f"{main}..HEAD"
    )
    merges = [line.split(" ", 2) for line in out.splitlines()]
    return [
        parent
        for _, parent, subject in merges
        if MERGES_MAIN.match(subject)
        and pr_tools.git("merge-base", "--is-ancestor", main, parent)[0] == 0
    ]


def branch_trailers(base: str) -> list[tuple[str, str]]:
    """The LLM trailers of the commits this branch adds, oldest first.

    The range is BASE..HEAD, which starts at the merge base. The PR targets the
    remote branch, so refs/remotes/origin/BASE is the base when it exists, else
    refs/heads/BASE. A stacked branch also carries main commits merged into it,
    so the range excludes main: only commits the branch itself wrote count. The
    main it merged can be newer than the known one, and is excluded too. Full
    ref names keep a tag named origin/BASE out. Git runs in the current
    directory, because the branch belongs to the repository the script is run
    from.
    """
    ref = _base_ref(base)
    main = _base_ref("main")
    span = [f"{ref or f'refs/heads/{base}'}..HEAD"]
    if main:
        span += [f"^{commit}" for commit in (main, *_merged_mains(main))]
    code, out = pr_tools.git(
        "log",
        "--reverse",
        "--format=%x1e%(trailers:only,unfold)",
        *span,
    )
    if code != 0:
        message = f"cannot list the commits in {base}..HEAD; is {base} fetched?"
        raise SystemExit(message)
    return trailer_lines(out, grammar.LINE)


def pr_trailers(number: int, target: str) -> list[tuple[str, str]]:
    """The LLM trailers of the commits GitHub lists for the pull request."""
    problem = f"cannot list the commits of PR {number}"
    if not target:
        error = f"{problem}: cannot determine its GitHub repository"
        raise SystemExit(error)
    endpoint = f"repos/{target}/pulls/{number}/commits"
    api = [
        pr_tools.find_tool(GH),
        "api",
        "--hostname",
        "github.com",
        "--paginate",
        "--slurp",
    ]
    done = pr_tools.run([*api, endpoint])
    pages = pr_github.gh_data(done)
    if not isinstance(pages, list):
        why = " ".join(done.stderr.split()) or "GitHub returned no commit list"
        error = f"{problem}: {why}"
        raise SystemExit(error)
    pages = cast("list[object]", pages)  # pragma: no mutate
    invalid = f"{problem}: GitHub returned invalid commit data"
    messages = commit_messages(pages, invalid)
    if not messages:
        error = f"{problem}: GitHub returned no commits"
        raise SystemExit(error)
    argv = [pr_tools.find_tool(GIT), "interpret-trailers", "--parse", "--no-divider"]
    found: list[tuple[str, str]] = []
    for message in messages:
        parsed = pr_tools.run(argv, stdin=message)
        if parsed.returncode != 0:
            error = f"cannot parse the commit trailers of PR {number}"
            raise SystemExit(error)
        found.extend(trailer_lines(parsed.stdout, grammar.LINE))
    return found


def posting_value(env: Mapping[str, str]) -> str | None:
    """The trailer value for the agent running this script, or None for a human."""
    committer = attribution.committer_identity(env)
    if committer is None:
        return None
    return format_value(committer.ident.attrs())


def session_refusal(env: Mapping[str, str], act: str) -> str | None:
    """Why the caller may not ACT; None for a session outside a managed run."""
    if any(env.get(name) for name in MANAGED_RUN_ENV):
        return f"a managed agent run can't {act}"
    # A posting value always names the caller's session.
    if posting_value(env) is None:
        return "can't establish the caller's identity"
    return None


def recorded_runs(values: Sequence[str]) -> dict[tuple[str, ...], str]:
    """The part of each trailer value whose session has a recorded run.

    A run is recorded when the session has a record in a store. Its ``part``
    field names the part; a record without a valid one is a build. A value that
    fails the grammar is skipped; ``description`` refuses it.
    """
    runs: dict[tuple[str, ...], str] = {}
    for value in values:
        session, _ = trailer_agent(value)
        valid = session and not grammar.check_value(value)
        record = load_record(session) if valid and session else {}
        if record:
            part = record.get("part")
            runs[identity_key(value)] = part if part in PARTS else "build"
    return runs


def live_pr(
    number: int,
) -> tuple[str | None, str | None, object, str | None]:
    """PR N's ``Opened-by``, ``Issue note`` and issue on GitHub, and its ``url``.

    The issue is the reference of the body's ``Issue`` line, None when there is
    none or it isn't a valid reference. Each line is None when the body has
    none. ``Opened-by`` is the one in the body's final paragraph. The URL is
    whatever gh reports, None when it reports none; ``target_of_pr`` takes it
    as it is.

    Raises:
        SystemExit: gh can't read the body, so the line can't be kept.
    """
    argv = [pr_tools.find_tool(GH), "pr", "view", str(number), "--json", "body,url"]
    done = pr_tools.run(argv)
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        why = " ".join((done.stderr or done.stdout).split())
        message = f"cannot read the body of PR {number} to keep its Opened-by: {why}"
        raise SystemExit(message)
    live = str(data.get("body") or "")  # pragma: no mutate -- no line
    return opened_line(live), note_line(live), data.get("url"), issue_of(live)


def _issue_ref(line: str) -> str | None:
    """The valid ``OWNER/REPO#N`` reference on an ``Issue:`` line, or None."""
    prefix = f"{ISSUE_KEY}:"
    if not line.startswith(prefix):
        return None
    ref = line[len(prefix) :].strip()
    return ref if valid_issue_reference(ref) else None


def issue_of(body: str) -> str | None:
    """The reference of the last valid ``Issue`` line of a PR body, or None."""
    raw = body.splitlines()
    flags, _ = fence_flags(raw)
    valid = [
        ref
        for line, in_code in zip(raw, flags, strict=True)
        if not in_code and (ref := _issue_ref(line)) is not None
    ]
    return valid[-1] if valid else None


def opened_by(env: Mapping[str, str]) -> tuple[str | None, str | None]:
    """The opener's root hash and ``Opened-by`` line, or (None, None).

    An opener whose value fails the trailer grammar, such as one without a
    model, gets a warning and neither.
    """
    ident = opened.opener(env)
    if ident is None:
        if models.detect(env) is not None:
            message = (
                f"warning: no {OPENED_KEY} line or ledger entry: "
                "cannot resolve the root session"
            )
            print(message, file=sys.stderr)
        return None, None
    value = format_value(ident.attrs())
    if why := grammar.check_value(value):
        message = f"warning: no {OPENED_KEY} line or ledger entry: {value}: {why}"
        print(message, file=sys.stderr)
        return None, None
    return ident.root, f"{OPENED_KEY}: {value}"


def description(
    checked: Checked,
    env: Mapping[str, str],
    found: Sequence[tuple[str, str]],
    opened_by: str | None = None,
) -> str:
    """Render the description using the posting session's attribution."""
    posting = posting_value(env)
    values = [value for _, value in found] + ([posting] if posting else [])
    runs = recorded_runs(values)
    text = format_description(checked, posting, found, opened_by, runs)
    vet_inputs(found, posting)
    resolvable = {identity_key(value) for _, value in found} | runs.keys()
    vet_rendered(llm_trailers(text), PARTS, resolvable)
    return text


def with_issue(text: str, checked: Checked, issue: str) -> str:
    """Append the issue to the trailer paragraph, opening it if necessary."""
    separator = "\n" if text == body_of(checked.rendered) else ""
    return f"{text}{separator}{ISSUE_KEY}: {issue}\n"


def with_issue_paragraph(checked: Checked, issue: str) -> Checked:
    """The draft with one ``Issue`` line, in a paragraph after its body.

    ``description`` adds the trailer paragraph after it, so the line lands in
    the paragraph before the final trailer paragraph. Any valid ``Issue`` line
    the draft already has outside fenced code is dropped.
    """
    flags, _ = fence_flags(checked.rendered)
    lines: list[str] = []
    dropped = False
    for line, in_code in zip(checked.rendered, flags, strict=True):
        if not in_code and _issue_ref(line) is not None:
            dropped = True
            continue
        if dropped and not line.strip() and (not lines or not lines[-1].strip()):
            continue
        dropped = False
        lines.append(line)
    while lines and not lines[-1].strip():
        lines.pop()
    return replace(checked, rendered=[*lines, "", f"{ISSUE_KEY}: {issue}"])
