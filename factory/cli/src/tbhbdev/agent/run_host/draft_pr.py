"""Open a draft for published work from a failed build."""

import os
import re
import textwrap
from contextlib import suppress
from functools import partial
from pathlib import Path
from typing import TYPE_CHECKING
from urllib.parse import quote

import httpx2

from tbhbdev.agent import credentials, push
from tbhbdev.agent import host_tools as agent_host_tools
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.decisions.runfiles_names import FETCHED_BASES, PR
from tbhbdev.agent.run_host.publication_plan import branch_name
from tbhbdev.guard import secret_scan
from tbhbdev.identity.commit import grammar
from tbhbdev.pull_request import attribution, opened, publish, size_gate, sizing
from tbhbdev.pull_request.body import UNFINISHED_MARK
from tbhbdev.pull_request.description import trailer_lines
from tbhbdev.pull_request.draft import Checked
from tbhbdev.pull_request.metadata import remote_head
from tbhbdev.support import host_tools, pr_title
from tbhbdev.support.github import tls as github_tls

if TYPE_CHECKING:
    from collections.abc import Sequence

    from tbhbdev.agent.run_host.state import Run

SAVE = "chore(agent): rescue the saved work of a failed run"
NO_TITLE = "no run commit has a valid pull request title"
TIME_LIMIT = 124
IO_SECONDS = 5


class DraftTitleError(ValueError):
    """The run has no verifiable title for a rescue draft."""


def title(subjects: Sequence[str], directory: Path) -> str | None:
    """Use the newest run subject that passes the pull request title check.

    When none passes, retry with each subject cut to the title limit, so a run
    whose subjects are all too long still gets a draft.
    """
    work = [subject for subject in subjects if subject != SAVE]
    cut = [
        textwrap.shorten(subject, pr_title.MAX_TITLE, placeholder="...")
        for subject in work
        if len(subject) > pr_title.MAX_TITLE
    ]
    return next(
        (
            candidate
            for candidate in (*work, *cut)
            if not pr_title.title_problems(candidate, cwd=directory)
        ),
        None,
    )


def body(branch_runs: str) -> str:
    """Return the fixed draft text, with the raw failure output linked."""
    return (
        f"{UNFINISHED_MARK}\n\n"
        "The run stopped before it finished, and the last commit saves its "
        "unfinished work.\n\n"
        "The branch hasn't passed review. Read the raw output of the failed run "
        f"in the [workflow runs for this branch]({branch_runs})."
    )


def open_draft(run: Run, workspace: Path, publication: str) -> None:
    """Try once after publication."""
    if publication not in ("published", "nothing to publish"):
        return
    result = "not opened: draft attempt failed"
    with suppress(Exception, SystemExit):
        try:
            if not run.files.path("head").exists():
                return
            tip = run.files.path("head").read_text().strip()
            base = run.files.path("base").read_text().strip()
            result = (
                f"not opened: {NO_TITLE}"
                if base == tip
                else _attempt(run, workspace, base, tip)
            )
        except DraftTitleError as exc:
            result = f"not opened: {exc}"
        except secret_scan.FindingRefusal:
            result = "not opened: gitleaks finds a secret in the PR title or body"
    if result:
        with suppress(Exception):
            run.files.write("log", f"draft pull request: {result}\n")


def _attempt(run: Run, workspace: Path, base: str, tip: str) -> str:
    branch = branch_name(run.files.name, run.request.start_ref)
    host, owner, name = repo.parts(run.request.repo)
    target = f"{owner}/{name}"
    if host != repo.DEFAULT_GIT_HOST:
        return "not opened: unsupported repository"
    endpoint = f"https://api.github.com/repos/{target}/pulls"
    account = next(
        c for c in run.settings.credentials if c.account == run.request.account
    )
    token = credentials.github_token(run.request, account)
    headers = {"Accept": "application/vnd.github+json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    with (
        httpx2.Client(
            headers=headers,
            timeout=IO_SECONDS,
            trust_env=False,
            verify=github_tls.public_roots(),
        ) as client,
        push.publication(run.files.root, workspace, tip) as directory,
    ):
        # Match PR 227's lookup, including PRs that have already closed.
        params = {"head": f"{owner}:{branch}", "state": "all", "per_page": 1}
        pulls = None
        with suppress(Exception):
            pulls = client.get(endpoint, params=params).raise_for_status().json()
        if not isinstance(pulls, list) or (not pulls and not token):
            return f"not opened: cannot check {branch}"
        if pulls:
            found: object = pulls[0]
            _keep_found(run, found)
            return ""
        url = f"https://github.com/{target}.git"
        remote = partial(push.remote_git, directory, token=token)
        ref = f"refs/heads/{branch}"
        listing = remote("ls-remote", "--symref", url, "HEAD", ref)
        base_branch = remote_head(listing)
        default_tip = re.search(r"^([0-9a-f]{40})\tHEAD$", listing, re.MULTILINE)
        on_origin = f"{tip}\t{ref}" in listing.splitlines()
        if not (base_branch and default_tip and on_origin):
            return "not opened: cannot verify the published tip and base branch"
        git = partial(push.history_git, directory)
        remote("fetch", "--no-tags", "--no-recurse-submodules", url, default_tip[1])
        records = git(
            "log",
            "--date-order",
            "--format=%H %T %s",
            f"{base}..{tip}",
            f"^{default_tip[1]}",
            *_fetched_exclusions(run),
        )
        subject = _draft_title(directory, base, records)
        query = quote(f"branch:{branch}", safe="")
        text = body(f"https://github.com/{target}/actions?query={query}")
        base_tree, tip_tree = git(
            "rev-parse", f"{default_tip[1]}^{{tree}}", f"{tip}^{{tree}}"
        ).splitlines()
        trees_match = base_tree == tip_tree
        problem = (
            None
            if trees_match
            else _size_problem(directory, default_tip[1], tip, branch)
        )
        if trees_match or problem:
            return f"not opened: {problem}" if problem else ""
        fmt = "--format=%(trailers:only,unfold)"
        found = trailer_lines(
            git("log", "--reverse", fmt, f"{default_tip[1]}..{tip}"), grammar.LINE
        )
        root, opener = attribution.opened_by(os.environ)
        text = attribution.description(
            Checked([], subject, [subject, text]), os.environ, found, opener
        )
        _scan(directory, base, subject, text)

        payload = {"title": subject, "head": branch, "draft": True}
        payload |= {"base": base_branch, "body": text}
        reply = client.post(endpoint, json=payload)
    return _record(run, reply, target, root)


def _fetched_exclusions(run: Run) -> list[str]:
    """Exclude history pinned before the run could move its tracking refs."""
    if all(ref == run.request.start_ref for ref in run.request.fetch_refs):
        return []
    fetched_bases = run.files.path(FETCHED_BASES.removeprefix("."))
    if not fetched_bases.is_file():
        message = "cannot verify the fetched base commits"
        raise DraftTitleError(message)
    return [f"^{commit}" for commit in fetched_bases.read_text().split()]


def _draft_title(directory: Path, base: str, records: str) -> str:
    subjects = [line.split(" ", 2)[2] for line in records.split("\n")[:-1]]
    for config in ("mise.toml", "cog.toml"):
        _copy_policy(directory, base, config)
    if (subject := title(subjects, directory)) is None:
        raise DraftTitleError(NO_TITLE)
    return subject


def _keep_found(run: Run, pull: object) -> None:
    """Record the number of the pull request found, replacing a failed lookup."""
    number = pull.get("number") if isinstance(pull, dict) else None
    if isinstance(number, int) and not isinstance(number, bool):
        run.files.write(PR.removeprefix("."), f"{number}\n")


def _record(run: Run, reply: httpx2.Response, target: str, root: str | None) -> str:
    number = reply.raise_for_status().json().get("number")
    if type(number) is not int or number < 1:
        return "not opened: PR creation returned no number"
    with suppress(Exception):
        run.files.write(PR.removeprefix("."), f"{number}\n")
        if root is not None:
            opened.record_opened(root, [f"{target}#{number}"])
        return f"opened {number}"
    return f"opened {number} (recording failed)"


def _scan(directory: Path, base: str, subject: str, text: str) -> None:
    """Use the starting tree's policy and the full scan for unknown visibility."""
    _copy_policy(directory, base, secret_scan.GITLEAKS_EXTENDS)
    gitleaks = agent_host_tools.account_tool("gitleaks")
    scanner = partial(secret_scan.scan, root=directory, gitleaks=gitleaks)
    publish.post_text(subject, text, "", scan=scanner)


def _size_problem(directory: Path, base: str, tip: str, branch: str) -> str | None:
    """Run the common counter with protected Git metadata and the pinned tree."""
    _copy_policy(directory, tip, ".github/pr-size-exempt.txt")
    search = host_tools.search()
    counter_path = ":".join((search, *host_tools.account_path(str(Path.home()))))
    env = {
        "PATH": search,
        "TMPDIR": str(directory),
        "GIT_DIR": str(directory),
        "GIT_WORK_TREE": str(directory),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_ATTR_SOURCE": tip,
    }
    counts = size_gate.size_counts(
        base,
        tip,
        head_branch=branch,
        scc=host_tools.resolve("scc", counter_path),
        git=host_tools.resolve("git"),
        env=env,
    )
    return sizing.size_excess(counts) if counts.failed else None


def _copy_policy(directory: Path, commit: str, name: str) -> None:
    git = partial(push.history_git, directory)
    if git("ls-tree", "--name-only", commit, "--", name):
        path = directory / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(git("show", f"{commit}:{name}"))
