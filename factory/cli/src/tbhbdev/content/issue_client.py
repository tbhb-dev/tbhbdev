"""GitHub API client, App-authenticated writes, visibility checks, and audit logging."""

import json
import os
import re
import subprocess  # nosec B404
from dataclasses import dataclass
from datetime import UTC, datetime
from difflib import SequenceMatcher
from html import unescape
from pathlib import Path
from typing import Protocol, cast
from urllib.parse import unquote

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content.model import Refused
from tbhbdev.support import gh_command
from tbhbdev.support.model import Invalid
from tbhbdev.support.vale import ValeError
from tbhbdev.support.vale import errors as vale_errors
lazy from tbhbdev.support.json import Json

CalledProcessError = subprocess.CalledProcessError
SubprocessError = subprocess.SubprocessError


@dataclass(frozen=True)
class IssueRef:
    owner: str
    repo: str
    number: int

    @property
    def path(self) -> str:
        return f"/repos/{self.owner}/{self.repo}/issues/{self.number}"

    @property
    def issue_id(self) -> str:
        return f"{self.owner}/{self.repo}#{self.number}"


class Client(Protocol):
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json: ...
    def graphql(self, query: str, variables: Json) -> Json: ...


class CheckText(Protocol):
    def __call__(
        self, api: Client, text: str, what: str, visibility: str, *, repo: str = ""
    ) -> None: ...


def _repo_from_path(path: str) -> str | None:
    match path.lstrip("/").split("/"):
        case ["repos", owner, name, *_]:
            return f"{owner}/{name}"
        case _:
            return None


_ISSUE_MUTATIONS = ("closeIssue(", "reopenIssue(", "unmarkIssueAsDuplicate(")


class GitHubClient:
    """Use gh for reads and one App's token for writes.

    The issues App writes most issues. The requests App writes Decision and
    Request issues, and never takes an Actions job token or the issues App.
    """

    def __init__(self) -> None:
        self._app = "issues"
        self._repo: str | None = None
        self._projects = False
        self._tokens: dict[tuple[str, bool], str] = {}

    def configure(
        self, repository: str, *, projects: bool = False, app: str = "issues"
    ) -> None:
        """Record the target repository, Projects access and the writing App."""
        self._repo = repository
        self._app = app
        self._projects = self._projects or projects

    def _job_token(self) -> str | None:
        """Return the token an Actions job passes in place of the vault."""
        if self._app != "issues" or os.environ.get("GITHUB_ACTIONS") != "true":
            return None
        return os.environ.get("GH_TOKEN") or None

    def _write_env(self, repository: str | None, *, projects: bool) -> dict[str, str]:
        if repository is None:
            message = "cannot determine repository for the App token"
            raise Refused(message)
        key = (repository, projects)
        token = (
            self._job_token()
            or self._tokens.get(key)
            or (self._tokens.get((repository, True)) if not projects else None)
        )
        if token is None:
            try:
                mint = (
                    agent_credentials.requests_write_token
                    if self._app == "requests"
                    else agent_credentials.issues_write_token
                )
                token = mint(repository, projects=projects)
            except Invalid as exc:
                raise Refused(str(exc)) from None
            self._tokens[key] = token
        env = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
        env["GH_TOKEN"] = token
        return env

    def _run(
        self,
        method: str,
        path: str,
        payload: Json | None = None,
        *,
        env: dict[str, str] | None = None,
    ) -> Json:
        argv = [gh_command.GH, "api", "--method", method, path]
        if payload is not None:
            argv += ["--input", "-"]
        done = gh_command.run(argv, stdin=json.dumps(payload), env=env)
        if method == "DELETE" and not done.stdout:
            return {}
        return cast("Json", json.loads(done.stdout))

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        if method.upper() == "GET":
            return self._run(method, path, payload)
        repo = self._repo or _repo_from_path(path)
        return self._run(
            method, path, payload, env=self._write_env(repo, projects=self._projects)
        )

    def graphql(self, query: str, variables: Json) -> Json:
        payload: Json = {"query": query, "variables": variables}
        env = None
        if not query.lstrip().startswith("query"):
            issue_only = any(name in query for name in _ISSUE_MUTATIONS)
            projects = self._projects or not issue_only
            env = self._write_env(self._repo, projects=projects)
        response = self._run("POST", "graphql", payload, env=env)
        if response.get("errors"):
            message = "GitHub GraphQL write failed"
            raise RuntimeError(message)
        return response


def visibility(api: Client, repo: str) -> str:
    """Require GitHub to confirm the exact repository and its visibility."""
    answer = api.rest("GET", f"/repos/{repo}")
    repo_visibility = answer.get("visibility")
    known = ("public", "internal", "private")
    if answer.get("full_name") == repo and repo_visibility in known:
        return cast("str", repo_visibility).upper()
    message = "cannot confirm issue repository visibility"
    raise Refused(message)


def audit(
    ref: IssueRef, verb: str, scan: str = "not-needed", *, caller: str = "tbhbdev"
) -> None:
    path = Path(
        os.environ.get(
            "TBHBDEV_AUDIT_LOG",
            str(Path.home() / ".local/state/tbhb/content-audit.jsonl"),
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "time": datetime.now(UTC).isoformat(),
        "verb": verb,
        "caller": caller,
        "repo": f"{ref.owner}/{ref.repo}",
        "number": ref.number,
        "scan": scan,
    }
    with path.open("a") as stream:
        stream.write(json.dumps(entry) + "\n")


# Free text that readers see; titles, labels and field values are short names.
_PROSE_TEXTS = frozenset({"issue body", "issue comment"})
_PRIVATE_PATH = re.compile(
    r"(?<![\w.-])(?:(?:Decisions|Reports|Designs|Plans|Issues)[\\/]"
    r"|(?:\.bazel_env|\.local[\\/](?:bin|share[\\/](?:mise|tbhbdev)"
    r"|state[\\/](?:tbhbdev|tbhb)))(?![\w.-]))"
)


def check_private_and_prose(
    prose: str | tuple[str, str], what: str, visibility: str
) -> None:
    """Raise Refused for a private path outside a private repository or a Vale error.

    Pass the old and new text as a pair to report only new Vale findings.
    The message names the line and rule of each finding, never the text.
    """
    previous, text = prose if isinstance(prose, tuple) else ("", prose)
    if visibility != "PRIVATE" and _PRIVATE_PATH.search(unquote(unescape(text))):
        message = (
            f"refusing {what}: private path. Keep the draft for a private destination."
        )
        raise Refused(message)
    if what not in _PROSE_TEXTS:
        return
    try:
        findings = vale_errors(text)
        if findings and previous:
            old = set(vale_errors(previous))
            diff = SequenceMatcher(
                None, previous.splitlines(), text.splitlines(), autojunk=False
            )
            matching: dict[int, int] = {}
            for before, after, size in diff.get_matching_blocks():
                old_range = range(before + 1, before + 1 + size)
                new_range = range(after + 1, after + 1 + size)
                matching.update(zip(new_range, old_range, strict=True))
            findings = [
                (line, rule)
                for line, rule in findings
                if (matching.get(line), rule) not in old
            ]
    except ValeError, OSError, SystemExit:
        message = f"cannot check {what} for prose"
        raise Refused(message) from None
    if findings:
        lines = "".join(f"\nline {line}: vale {rule}" for line, rule in findings)
        message = f"refusing {what}: Vale errors{lines}"
        raise Refused(message)
