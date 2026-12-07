"""GitHub API client, App-authenticated writes, visibility checks, and audit logging."""

import json
import os
import subprocess  # nosec B404
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol, cast

from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.agent.model import Invalid
from tbhbdev.content_model import Json, Refused
from tbhbdev.support import gh_command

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
ISSUES_APP = "tbhb-dev-agent-issues"
REQUESTS_APP = "tbhb-dev-agent-requests"


class GitHubClient:
    """Use gh for reads and the issues or requests App token for writes."""

    def __init__(self) -> None:
        self._repo: str | None = None
        self._projects = False
        self._app = ISSUES_APP
        self._tokens: dict[tuple[str, str, bool], str] = {}

    @property
    def app(self) -> str:
        """Return the configured GitHub App name."""
        return self._app

    def configure(
        self, repository: str, *, projects: bool = False, app: str = ISSUES_APP
    ) -> None:
        """Record the target repository, Projects access, and App identity."""
        self._repo = repository
        self._projects = self._projects or projects
        self._app = app

    @staticmethod
    def _job_token() -> str | None:
        """Return the token an Actions job passes in place of the vault."""
        if os.environ.get("GITHUB_ACTIONS") != "true":
            return None
        return os.environ.get("GH_TOKEN") or None

    def _write_env(self, repository: str | None, *, projects: bool) -> dict[str, str]:
        if repository is None:
            message = "cannot determine repository for issues App token"
            raise Refused(message)
        key = (self._app, repository, projects)
        token = (
            self._job_token()
            or self._tokens.get(key)
            or (
                self._tokens.get((self._app, repository, True))
                if not projects
                else None
            )
        )
        if token is None:
            try:
                token = (
                    agent_credentials.requests_write_token(
                        repository, projects=projects
                    )
                    if self._app == REQUESTS_APP
                    else agent_credentials.issues_write_token(
                        repository, projects=projects
                    )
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
    ref: IssueRef,
    verb: str,
    scan: str = "not-needed",
    *,
    caller: str = "tbhbdev",
    app: str | None = None,
) -> None:
    path = Path(
        os.environ.get(
            "TBHBDEV_AUDIT_LOG",
            str(Path.home() / ".local/state/tbhb/content-audit.jsonl"),
        )
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    entry: Json = {
        "time": datetime.now(UTC).isoformat(),
        "verb": verb,
        "caller": caller,
        "repo": f"{ref.owner}/{ref.repo}",
        "number": ref.number,
        "scan": scan,
    }
    if app is not None:
        entry["app"] = app
    with path.open("a") as stream:
        stream.write(json.dumps(entry) + "\n")
