"""Post a review run's verdict host-side with the run's token.

The sandbox writes the draft file. Run-host validates it, adds the run's
identity to the body and posts it against the pinned commit after the run ends.
"""

import contextlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, cast
from urllib.parse import quote

import httpx2

from tbhbdev.agent import credentials, host_tools, runfiles
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.decisions import request as requests
from tbhbdev.agent.model import Harness, Invalid
from tbhbdev.agent.worktree import git as worktree_git
from tbhbdev.content import makers as content_makers
from tbhbdev.content.review import check_review
from tbhbdev.gh_app import api as gh_app_api
from tbhbdev.identity import models as identity_models
from tbhbdev.identity import records as identity_records
from tbhbdev.identity import storage as identity_storage
from tbhbdev.identity import trailers as identity_trailers
from tbhbdev.identity.commit import grammar as identity_commit_grammar
from tbhbdev.pull_request.frontmatter import parse_frontmatter
from tbhbdev.pull_request.size_gate import SIZE_REVIEW, size_verdict
from tbhbdev.review import review, review_doc
from tbhbdev.support.github import tls as github_tls
lazy from tbhbdev.support.json import JSON, as_dict

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.agent.run_host.state import Prepared, Run

VERDICTS = frozenset({"GO", "BLOCK", "NO-GO"})
DRAFT_NAME = re.compile(r"review-([1-9][0-9]*)(?:\.doc)?\.md")
DRAFT_LIMIT = 64 * 1024
OUTPUT_LIMIT = 16 * 1024 * 1024
TIMEOUT = httpx2.Timeout(20.0, connect=5.0)
MAYBE_POSTED = "look at the pull request, the review may be there"


class PostRefusedError(review_doc.ReviewError):
    """The draft or the API refused; the message is safe to log."""


@dataclass(frozen=True)
class Submission:
    """One review to post: the draft text and what the post must match."""

    repository: str
    number: int
    text: str
    commit: str
    stamp: str
    root: Path
    verdict: str
    document: bool = False
    # The merge base that a review in afakt saw the change from. Such a review
    # can't post a comment, and its approval needs the same merge base on GitHub.
    merge_base: str | None = None


def find_draft(workspace: Path) -> tuple[int, str, bool]:
    """Read the run's draft using the same preference as the review CLI.

    Raises:
        PostRefusedError: The run did not leave drafts for exactly one pull request.
    """
    directory = workspace / ".git" / identity_storage.STORE
    found = {
        int(match[1])
        for path in directory.glob("review-*.md")
        if (match := DRAFT_NAME.fullmatch(path.name))
    }
    if len(found) != 1:
        message = f"expected one review draft, found {len(found)}"
        raise PostRefusedError(message)
    (number,) = found
    path, document = review.select_draft(number, directory=directory)
    return number, runfiles.read_owned(path, DRAFT_LIMIT, "review draft"), document


def draft_scan_problems(workspace: Path) -> tuple[int, list[tuple[int, str]]] | None:
    """Scan a workspace's review draft body for secrets, or None if absent/invalid."""
    try:
        number, text, document = find_draft(workspace)
        with contextlib.chdir(workspace):
            problems = review.scan_draft(text, document=document)
    except ValueError, OSError:
        return None
    return number, problems


def event_problem(verdict: str, event: str) -> str | None:
    """Why the draft's event contradicts the verdict line, or None if it fits.

    A comment takes no approval back, so a blocking verdict has to request changes.
    """
    wanted = "APPROVE" if verdict == "GO" else "REQUEST_CHANGES"
    if event == wanted or (verdict == "GO" and event == "COMMENT"):
        return None
    return f"the draft's event is {event}, but VERDICT: {verdict} needs {wanted}"


def draft_event_problem(workspace: Path, verdict: str) -> str | None:
    """Compare a workspace's review draft with the verdict; None if unreadable."""
    try:
        number, text, document = find_draft(workspace)
        if document:
            go = review.parse_document(text, number).verdict == "GO"
            event = "APPROVE" if go else "REQUEST_CHANGES"
        else:
            event = str(cast("JSON", parse_frontmatter(text)[0])["event"])
    except ValueError, KeyError, TypeError, OSError:
        return None
    return event_problem(verdict, event)


def validate_document(sub: Submission) -> tuple[JSON, str]:
    """Check a schema 2 draft against the pull request and pinned head."""
    try:
        doc = review.parse_document(sub.text, sub.number)
    except review_doc.ReviewError as exc:
        raise PostRefusedError(str(exc)) from exc
    _, owner, name = repo.parts(sub.repository)
    if doc.repo != f"{owner}/{name}":
        message = "the draft's repo isn't the run's repository"
        raise PostRefusedError(message)
    if doc.head_sha != sub.commit:
        message = "the draft's head_sha isn't the commit the run reviewed"
        raise PostRefusedError(message)
    if problems := check_review(doc.body, metadata=doc.metadata, root=sub.root):
        raise PostRefusedError(problems[0])
    event = "APPROVE" if doc.verdict == "GO" else "REQUEST_CHANGES"
    body = f"{review_doc.render(doc)}\n{sub.stamp}\n"
    return {**doc.metadata, "event": event}, body


def validate(sub: Submission) -> tuple[JSON, str]:
    """Check the draft host-side and return (frontmatter, body).

    Raises:
        PostRefusedError: The draft fails a check, names another head than the
            run reviewed, or asks for an event a run can't post.
    """
    if sub.document:
        return validate_document(sub)
    try:
        # check_text looks for the pin from the current directory.
        with contextlib.chdir(sub.root):
            problems = review.check_text(sub.text, sub.number, lint=False)
    except RecursionError as exc:
        message = "the draft frontmatter is nested too deeply"
        raise PostRefusedError(message) from exc
    if problems:
        line, why = problems[0]
        message = f"the draft fails its checks: line {line}: {why}"
        raise PostRefusedError(message)
    meta, body = parse_frontmatter(sub.text)
    fields = cast("JSON", meta)
    if str(fields["commit_id"]).lower() != sub.commit.lower():
        message = "the draft's commit_id isn't the commit the run reviewed"
        raise PostRefusedError(message)
    prose = body.strip("\n")
    return fields, f"{prose}\n\n{sub.stamp}\n"


def api(method: str, url: str, token: str, payload: JSON | None = None) -> object:
    """One GitHub API call; any 2xx is success.

    Raises:
        PostRefusedError: GitHub refuses or can't be reached.
    """
    try:
        response = httpx2.request(
            method,
            url,
            headers={
                "Authorization": f"Bearer {token}",
                "Accept": "application/vnd.github+json",
            },
            json=payload,
            timeout=TIMEOUT,
            verify=github_tls.public_roots(),
        )
    except httpx2.HTTPError as exc:
        message = f"the {method} request failed: {type(exc).__name__}"
        raise PostRefusedError(message) from exc
    if not response.is_success:
        message = f"GitHub refused the {method} with status {response.status_code}"
        raise PostRefusedError(message)
    try:
        return response.json() if response.content else None
    except ValueError:
        # A 2xx whose body isn't JSON still means the request succeeded.
        return None


def pull_head(data: object) -> str | None:
    head = data.get("head") if isinstance(data, dict) else None
    sha = head.get("sha") if isinstance(head, dict) else None
    return sha if isinstance(sha, str) else None


def send(run: Run, url: str, token: str, payload: JSON | None) -> object:
    """Send the one POST that a run may make.

    Raises:
        PostRefusedError: The run sent a POST before, it was stopped, or the POST
            failed.
    """
    # A stop writes `stop` first and then looks for `review.sent`. This does the
    # reverse, so at least one of the two sees the other, without a lock.
    try:
        run.files.path("review.sent").touch(0o600, exist_ok=False)
    except FileExistsError:
        message = f"the run already sent one; {MAYBE_POSTED}"
        raise PostRefusedError(message) from None
    if run.files.path("stop").exists(follow_symlinks=False):
        message = "the run was stopped before the post"
        raise PostRefusedError(message)
    try:
        return api("POST", url, token, payload)
    except PostRefusedError as exc:
        message = f"{exc}; {MAYBE_POSTED}"
        raise PostRefusedError(message) from exc


def compare(run: Run, path: str) -> object:
    """Read the diff with the review run's read-only App permissions."""
    try:
        token = credentials.fetch_token(run.request, run.settings)
    except Invalid:
        token = None
    if token is None:
        message = "read-only reviews App token unavailable"
        raise PostRefusedError(message)
    return api("GET", path, token)


def host_gitleaks() -> str:
    """Find gitleaks the way run-host finds its other tools, not on its own PATH.

    Raises:
        PostRefusedError: Neither the host search path nor the account has it.
    """
    try:
        return host_tools.account_tool("gitleaks")
    except Invalid as exc:
        raise PostRefusedError(str(exc)) from None


def checked(sub: Submission) -> tuple[JSON, str]:
    """The frontmatter and body to post, after every check that needs no token.

    Raises:
        PostRefusedError: A check fails, or the event contradicts the verdict line.
    """
    fields, body = validate(sub)
    review_doc.scan_post(body, "the review", gitleaks=host_gitleaks())
    event = str(fields["event"])
    if problem := event_problem(sub.verdict, event):
        raise PostRefusedError(problem)
    if sub.merge_base and event == "COMMENT":
        message = "the draft's event is COMMENT, but a review in afakt needs a decision"
        raise PostRefusedError(message)
    return fields, body


def live_merge_base(run: Run, pull: object, repository: str, head: str) -> object:
    """GitHub's merge base of HEAD and the branch that PULL now merges into."""
    # `base.sha` can be older than the branch, so compare with the branch itself.
    base = as_dict((as_dict(pull) or {}).get("base")) or {}
    ref = quote(str(base.get("ref")))
    found = compare(run, f"{repository}/compare/{ref}...{head}?per_page=1")
    return (as_dict((as_dict(found) or {}).get("merge_base_commit")) or {}).get("sha")


def check_approval(run: Run, sub: Submission, repository: str, token: str) -> None:
    """Refuse an approval unless the pull request is open and as the run judged it.

    Raises:
        PostRefusedError: The head or the merge base moved, or it isn't open.
    """
    pull = api("GET", f"{repository}/pulls/{sub.number}", token)
    if pull_head(pull) != sub.commit:
        message = "the pull request head moved since the run judged it"
        raise PostRefusedError(message)
    if cast("JSON", pull).get("state") != "open":
        message = "the pull request isn't open"
        raise PostRefusedError(message)
    if sub.merge_base and sub.merge_base != live_merge_base(
        run, pull, repository, sub.commit
    ):
        message = "the pull request has another merge base than the run judged"
        raise PostRefusedError(message)


def create(
    sub: Submission, review_parts: tuple[JSON, str], token: str, run: Run
) -> int | None:
    """Post what `checked` returned once; return the review id if GitHub sent one.

    Raises:
        PostRefusedError: An approval no longer fits the pull request, or `send`
            refuses.
    """
    fields, body = review_parts
    _, owner, name = repo.parts(sub.repository)
    repository = f"https://api.github.com/repos/{owner}/{name}"
    base = f"{repository}/pulls/{sub.number}"
    event = str(fields["event"])

    def request(method: str, path: str, payload: JSON | None) -> object:
        if method != "POST":
            return api(method, path, token, payload)
        if event == "APPROVE":
            check_approval(run, sub, repository, token)
        return send(run, path, token, payload)

    # submit_review validates the rendered body from the current directory.
    with contextlib.chdir(sub.root):
        return review_doc.submit_review(
            request,
            review_doc.ReviewSubmission(
                base, sub.commit, body, event, fields if sub.document else None
            ),
            compare=lambda path: compare(run, path),
            warn=lambda message: run.files.write("log", f"{message}\n"),
        )


def _missing_session_reason(
    slug: str, *, has_records: bool, saw_run: bool, saw_root: bool
) -> str:
    if not has_records:
        return "missing root session record"
    if not saw_run:
        return "missing run hash in session records"
    if not saw_root:
        return "missing root session hash"
    return f"missing {slug} harness version"


def run_session(run: Run, workspace: Path, slug: str) -> tuple[str, str]:
    """The root session hash and versioned harness the run's hooks recorded.

    Raises:
        PostRefusedError: A prerequisite for the run's root session record is missing.
    """
    run_id = run.files.name
    run_hash = identity_records.sha256_64(run_id)
    prefix = f"{slug}:"
    sessions = workspace / ".git" / identity_storage.STORE / "sessions"
    paths = sorted(sessions.glob("*.json"))
    saw_run = False
    saw_root = False
    for path in paths:
        record = identity_storage.read_record(path)
        if record.get("run") != run_hash:
            continue
        saw_run = True
        session = identity_records.hash_ok(record.get("root"))
        if not session or identity_records.hx(session) != path.stem:
            continue
        saw_root = True
        harness = identity_records.as_str(record.get("harness"))
        if harness and harness.startswith(prefix) and len(harness) > len(prefix):
            return session, harness
    reason = _missing_session_reason(
        slug, has_records=bool(paths), saw_run=saw_run, saw_root=saw_root
    )
    message = f"{reason} for run {run_id} ({run_hash})"
    raise PostRefusedError(message)


def _identity_key(harness: Harness) -> str:
    """The name that the identity tables give HARNESS."""
    return identity_models.ANTIGRAVITY if harness is Harness.AGY else harness.value


def provider_of(harness: Harness, model: str | None) -> str | None:
    """The provider of the model that HARNESS runs, or None if it can't be told."""
    named, _ = identity_models.model_effort(_identity_key(harness), model, None)
    return content_makers.provider(named or "")


def makers(clone: Path, base: str, head: str) -> set[str]:
    """The providers that wrote the commits of ``base..head`` in ``clone``.

    Raises:
        Invalid: Git fails, there is no commit, or one has no known provider.
    """
    log = worktree_git.read_bytes(
        clone, "log", "--no-show-signature", "-z", "--format=%H%n%B", f"{base}..{head}"
    )
    commits: dict[str, list[tuple[bool, dict[str, str]]]] = {}
    for record in filter(None, log.decode(errors="replace").split("\0")):
        sha, _, message = record.partition("\n")
        commits[sha] = content_makers.generated(
            (
                value
                for key, value in identity_trailers.llm_trailers(message)
                if key == identity_trailers.KEY_GEN
            ),
            identity_trailers.ATTR_PAIR.findall,
        )
    if not commits:
        message = f"there is no commit in {base}..{head}"
        raise Invalid(message)
    providers, why = content_makers.builder_providers(commits)
    if why:
        raise Invalid(why)
    return providers


def harness_slug(run: Run) -> str:
    """The name that trailers give the run's harness."""
    return identity_models.SLUGS[_identity_key(run.request.harness)]


def stamp(run: Run, workspace: Path) -> str:
    """Build the attribution from the session that the run's hooks recorded."""
    return trailer(run, *run_session(run, workspace, harness_slug(run)))


def trailer(run: Run, session: str, harness: str) -> str:
    """Build the host-written attribution for the review.

    Raises:
        PostRefusedError: The run's effort or a value doesn't fit the grammar.
    """
    request = run.request
    key = _identity_key(request.harness)
    try:
        raw_effort = requests.review_effort(request)
    except Invalid as exc:
        raise PostRefusedError(str(exc)) from exc
    model, effort = identity_models.model_effort(key, request.model, raw_effort)
    value = identity_trailers.format_value(
        {
            "effort": effort or "",
            "harness": harness,
            "run": identity_records.sha256_64(run.files.name),
            "model": model or "",
            "session": session,
            "surface": request.kind.value,
            "variant": request.variant or "",
        }
    )
    if why := identity_commit_grammar.check_value(value):
        message = f"invalid LLM trailer: {why}"
        raise PostRefusedError(message)
    return f"{identity_trailers.KEY_GEN}: {value}"


def final_verdict_line(run: Run) -> str:
    """Read the last line of the run's final output."""
    for suffix in ("out.final", "out"):
        try:
            answer = runfiles.read_owned(
                run.files.path(suffix), OUTPUT_LIMIT, "review output"
            )
        except FileNotFoundError:
            continue
        return answer.rstrip().rpartition("\n")[2]
    return ""


def check_verdict(run: Run) -> str:
    """Read the final `VERDICT: GO|BLOCK|NO-GO` line, with the run's sha if any."""
    label, _, rest = final_verdict_line(run).partition(" ")
    verdict, _, sha = rest.partition(" ")
    if (
        label == "VERDICT:"
        and verdict in VERDICTS
        and (not sha or sha == run.request.commit)
    ):
        return verdict
    message = "no verdict line at the end of the final answer, or it names another head"
    raise PostRefusedError(message)


def _posting_token(run: Run, permissions: dict[str, str]) -> str:
    try:
        token = credentials.review_post_token(
            run.request, run.settings, permissions=permissions
        )
    except Invalid as error:
        raise PostRefusedError(str(error)) from None
    if token is None:
        raise PostRefusedError(credentials.review_token_unavailable(permissions))
    return token


def post_size_review(run: Run) -> None:
    """Post a sizing decision as a status on the commit the run reviewed."""
    head = run.request.commit or ""
    verdict = size_verdict(final_verdict_line(run), head)
    if verdict is None:
        message = "no sizing verdict at the end of the final answer for the pinned head"
        raise PostRefusedError(message)
    token = _posting_token(run, credentials.SIZE_REVIEW_POST_PERMISSIONS)
    _, owner, name = repo.parts(run.request.repo)
    send(
        run,
        f"{gh_app_api.API}/repos/{owner}/{name}/statuses/{head}",
        token,
        {
            "context": SIZE_REVIEW,
            "state": "success" if verdict == "OVERRIDE" else "failure",
            "description": f"Sizing review verdict: {verdict}",
        },
    )
    run.files.write("review", f"{owner}/{name}@{head} {verdict}")


def _read(run: Run, workspace: Path) -> Submission:
    """The draft that the run left in its checkout, with its final verdict."""
    verdict = check_verdict(run)
    number, text, document = find_draft(workspace)
    commit = run.request.commit or ""
    signed = stamp(run, workspace)
    return Submission(
        run.request.repo, number, text, commit, signed, workspace, verdict, document
    )


def _submit(run: Run, read: Callable[[], Submission]) -> None:
    sub = read()
    parts = checked(sub)
    # The posting token exists only from here on.
    token = _posting_token(run, credentials.REVIEW_POST_PERMISSIONS)
    identifier = create(sub, parts, token, run)
    run.files.write(
        "review", f"{sub.repository}#{sub.number} {identifier or 'unknown'}"
    )


def _once(run: Run, step: Callable[[], None]) -> bool:
    """Run STEP unless the run has posted already, and log why it refused."""
    if run.files.path("review").exists():
        return True
    try:
        step()
    except review_doc.ReviewError as refusal:
        run.files.write("log", f"review not posted: {refusal}\n")
        return False
    return True


def post(run: Run, read: Callable[[], Submission]) -> bool:
    """Ensure the review that READ returns is checked, posted and recorded."""
    return _once(run, lambda: _submit(run, read))


def posted(run: Run, prepared: Prepared) -> bool:
    """Ensure the run's review is posted and recorded."""
    if run.request.variant == SIZE_REVIEW:
        return _once(run, lambda: post_size_review(run))
    return post(run, lambda: _read(run, Path(prepared.paths.worktree)))
