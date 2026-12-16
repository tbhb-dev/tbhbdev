"""GitHub API client, App-authenticated writes, visibility checks, and audit logging."""

import json
import os
import re
import subprocess  # nosec B404
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime
from html import unescape
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast
from urllib.parse import unquote

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.content.model import Refused
from tbhbdev.support import gh_command
from tbhbdev.support.model import Invalid
from tbhbdev.support.vale import ValeError
from tbhbdev.support.vale import errors as vale_errors
lazy from tbhbdev.support.json import Json, JSONValue

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

CalledProcessError = subprocess.CalledProcessError
SubprocessError = subprocess.SubprocessError


def http_status(exc: subprocess.CalledProcessError) -> int | None:
    """Extract the HTTP status reported by gh."""
    match = re.search(r"\(HTTP (\d{3})\)", exc.stderr or "")
    return int(match[1]) if match else None


_GRAPHQL_REFUSALS = frozenset(
    {"FORBIDDEN", "INSUFFICIENT_SCOPES", "NOT_FOUND"}
    | {"RATE_LIMITED", "SAML_ENFORCEMENT_FAILED", "UNPROCESSABLE"}
)


def _graphql_rejected(payload: object) -> bool:
    if not isinstance(payload, dict):
        return False
    body = cast("dict[str, JSONValue]", payload)
    errors, data = body.get("errors"), body.get("data")
    return (
        isinstance(errors, list)
        and bool(errors)
        and not (isinstance(data, dict) and any(v is not None for v in data.values()))
        and all(
            isinstance(e, dict) and e.get("type") in _GRAPHQL_REFUSALS for e in errors
        )
    )


def rejected(exc: subprocess.CalledProcessError) -> bool:
    """Say whether GitHub refused a write, as opposed to losing its reply."""
    status = http_status(exc)
    if status is not None:
        return (
            HTTPStatus.BAD_REQUEST <= status < HTTPStatus.INTERNAL_SERVER_ERROR
            and status != HTTPStatus.REQUEST_TIMEOUT
        )
    with suppress(ValueError, TypeError):
        return _graphql_rejected(json.loads(exc.stdout or ""))
    return False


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


def relationship_client(
    client: Client | None,
    first: IssueRef,
    second: IssueRef,
    factory: object,
) -> Client:
    """Return client, or configure a new GitHubClient for a cross-repo write."""
    extra = (
        (f"{second.owner}/{second.repo}",)
        if first.owner == second.owner and first.repo != second.repo
        else ()
    )
    gh_type = isinstance(factory, type) and issubclass(factory, GitHubClient)
    if client is not None and not (
        gh_type and isinstance(client, GitHubClient) and extra
    ):
        return client
    api = cast("Callable[[], Client]", factory)()
    if gh_type and isinstance(api, GitHubClient):
        api.configure(f"{first.owner}/{first.repo}", extra_repositories=extra)
    return api


_ISSUE_MUTATIONS = (
    "closeIssue(",
    "reopenIssue(",
    "setIssueStatus(",
    "unmarkIssueAsDuplicate(",
)


class GitHubClient:
    """Use gh for reads and one App's token for writes.

    The issues App writes most issues. The requests App writes Decision and
    Request issues, and never takes an Actions job token or the issues App.
    """

    def __init__(self) -> None:
        self._app = "issues"
        self._repo: str | None = None
        self._projects = False
        self._extra_repos: tuple[str, ...] = ()
        self._tokens: dict[tuple[str, bool, tuple[str, ...]], str] = {}

    def configure(
        self,
        repository: str,
        *,
        projects: bool = False,
        app: str = "issues",
        extra_repositories: Sequence[str] = (),
    ) -> None:
        """Record the target repository, Projects access and the writing App."""
        self._repo = repository
        self._app = app
        self._projects = self._projects or projects
        self._extra_repos = tuple(extra_repositories)

    def _job_token(self) -> str | None:
        """Return the token an Actions job passes in place of the vault."""
        if self._app != "issues" or os.environ.get("GITHUB_ACTIONS") != "true":
            return None
        return os.environ.get("GH_TOKEN") or None

    def _write_env(
        self,
        repository: str | None,
        *,
        projects: bool,
        extra_repositories: tuple[str, ...] = (),
    ) -> dict[str, str]:
        if repository is None:
            message = "cannot determine repository for the App token"
            raise Refused(message)
        key = (repository, projects, extra_repositories)
        token = (
            self._job_token()
            or self._tokens.get(key)
            or (
                self._tokens.get((repository, True, extra_repositories))
                if not projects
                else None
            )
        )
        if token is None:
            try:
                if self._app == "requests":
                    token = agent_credentials.requests_write_token(
                        repository, projects=projects
                    )
                elif extra_repositories:
                    token = agent_credentials.issues_write_token(
                        repository,
                        projects=projects,
                        extra_repositories=extra_repositories,
                    )
                else:
                    token = agent_credentials.issues_write_token(
                        repository, projects=projects
                    )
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
        repo = _repo_from_path(path) or self._repo
        same_repo = repo == self._repo
        projects = self._projects if same_repo else False
        extra = self._extra_repos if same_repo else ()
        return self._run(
            method,
            path,
            payload,
            env=self._write_env(repo, projects=projects, extra_repositories=extra),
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
            if _graphql_rejected(response):
                raise Refused(message)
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
# Fixed text the tools write into a stored body: the attribution trailer lines
# (the shape of identity/trailers.py LLM_LINES) and the colon after the ID of a
# numbered AC or V bullet. Blanked, not removed, so line numbers stay true; item
# prose and every other line reach Vale unchanged.
_TRAILER_LINE = re.compile(
    r"^(?:Generated-by|Assisted-by):[ \t]*(?:LLM|tbhbdev)\b.*", re.MULTILINE
)
_ITEM_ID_COLON = re.compile(r"^([ \t]*[-*][ \t]+(?:AC|V)\d+):", re.MULTILINE)
# The labels a status move writes into its note: the status line is a fixed
# name from the Work statuses, and the colon after "Reason" precedes free text.
_STATUS_LINE = re.compile(r"^Work status:[ \t]*.*", re.MULTILINE)
_REASON_COLON = re.compile(r"^(Reason):", re.MULTILINE)


def check_private_and_prose(text: str, what: str, visibility: str) -> None:
    """Raise Refused for a private path outside a private repository or a Vale error.

    The message names the line and rule of each finding, never the text.
    """
    if visibility != "PRIVATE" and _PRIVATE_PATH.search(unquote(unescape(text))):
        message = (
            f"refusing {what}: private path. Keep the draft for a private destination."
        )
        raise Refused(message)
    if what not in _PROSE_TEXTS:
        return
    if what == "issue body":
        text = _TRAILER_LINE.sub("", text)
        text = _ITEM_ID_COLON.sub(r"\1 ", text)
    else:
        text = _STATUS_LINE.sub("", text)
        text = _REASON_COLON.sub(r"\1 ", text)
    try:
        findings = vale_errors(text)
    except ValeError, OSError:
        message = f"cannot check {what} for prose"
        raise Refused(message) from None
    if findings:
        lines = "".join(f"\nline {line}: vale {rule}" for line, rule in findings)
        message = f"refusing {what}: Vale errors{lines}"
        raise Refused(message)
