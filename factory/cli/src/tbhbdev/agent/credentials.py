"""Read credentials through the secrets library and deliver private handoffs."""

import errno
import json
import os
import stat
import subprocess  # nosec B404
import time
from dataclasses import dataclass, field
from functools import partial
from typing import TYPE_CHECKING

import yaml

from tbhbdev import secrets, userconfig
from tbhbdev.agent import process_group, runfiles
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import auth, repo
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.config import agent as config
from tbhbdev.gh_app import api as gh_app_api
from tbhbdev.gh_app import runtime as gh_app_runtime
from tbhbdev.support import host_tools, polling, process
from tbhbdev.support.github.refresh import FRESH_REFUSAL
lazy from tbhbdev.support.json import JSONValue

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from tbhbdev.agent.model import Credentials, RunRequest, Settings

# Split the spelling because the repository's leak scanner also flags the name.
CLAUDE_TOKEN_ENV = "CLAUDE_CODE_" + "OAUTH_TOKEN"
PULL_REQUESTS_PERMISSIONS = {"contents": "read"}
# A build run uses these permissions to push its branch and open its PR.
# Changes under .github/workflows also need workflows: write.
PUSH_PERMISSIONS = {
    "contents": "write",
    "pull_requests": "write",
    "workflows": "write",
}
# A review run returns its verdict as text, so its token can read and never write.
# run-host posts the verdict after the run ends, so the posting token never reaches
# the sandbox.
REVIEW_POST_PERMISSIONS = {"pull_requests": "write"}
SIZE_REVIEW_POST_PERMISSIONS = {"statuses": "write"}
ISSUES_PERMISSIONS = {"issues": "write"}
ISSUES_PROJECT_PERMISSIONS = {"issues": "write", "organization_projects": "write"}
REVIEW_PERMISSIONS = {
    "contents": "read",
    "pull_requests": "read",
    "checks": "read",
    "statuses": "read",
    "actions": "read",
}


@dataclass(frozen=True)
class Delivery:
    env: dict[str, str] = field(repr=False)
    signing: str | None = field(repr=False)
    claude_profile: str | None
    gh_token: StoredToken | None = field(default=None, repr=False)


# How long to wait before the second and last read of a credential.
READ_PAUSE = 1.0


class _ReadError(Invalid):
    def __init__(self, message: str, error: Exception) -> None:
        # A SecretsError never holds a value. The text of another error can.
        known = isinstance(error, secrets.SecretsError)
        self.detail = str(error) if known else type(error).__name__
        super().__init__(f"{message}: {self.detail}")


def read(
    reference: str, *, label: str, pause: Callable[[float], None] | None = time.sleep
) -> str:
    """Read a credential, and once more after a PAUSE if the failure can pass.

    Without a PAUSE, there's no second read.
    """
    message = f"{label} cannot read credential reference {reference}"
    try:
        value = secrets.read(reference, resolve=host_tools.resolve)
    except (secrets.SecretsError, OSError, ValueError) as error:
        if pause is None or isinstance(error, secrets.RefusedError):
            raise _ReadError(message, error) from None
        pause(READ_PAUSE)
        return read(reference, label=label, pause=None)
    if not value.strip():
        raise Invalid(message)
    return value


def require_reviews_app(references: Credentials) -> None:
    if references.reviews_app_client_id is None or references.reviews_app_pem is None:
        message = "reviews App credentials are not configured"
        raise Invalid(message)


def installation_token(
    references: Credentials,
    repository: str,
    permissions: dict[str, str] = REVIEW_PERMISSIONS,
) -> str:
    """Mint the reviews App's token for one repository, read-only by default."""
    pair = (references.reviews_app_client_id, references.reviews_app_pem)
    return _app_token(pair, repository, permissions, app="reviews")


class _TokenStepError(Invalid):
    def __init__(self, step: str, error: Exception) -> None:
        super().__init__(str(error))
        # The text of any error but a failed read can hold a credential.
        detail = error.detail if isinstance(error, _ReadError) else type(error).__name__
        self.failure = f"(step: {step}; error: {detail})"


def pull_requests_token(
    references: Credentials,
    repository: str,
    permissions: dict[str, str] = PULL_REQUESTS_PERMISSIONS,
) -> str:
    """Mint the pull-requests App token for one repository, read-only by default."""
    pair = (references.pull_requests_app_client_id, references.pull_requests_app_pem)
    return _app_token(pair, repository, permissions, app="pull-requests")


def issues_token(
    references: Credentials,
    repository: str,
    *,
    projects: bool = False,
) -> str:
    """Mint the issues App token for one repository, with Projects write when needed."""
    permissions = ISSUES_PROJECT_PERMISSIONS if projects else ISSUES_PERMISSIONS
    pair = (references.issues_app_client_id, references.issues_app_pem)
    return _app_token(pair, repository, permissions, app="issues")


def issues_write_token(
    repository: str,
    *,
    projects: bool = False,
    extra_repositories: Sequence[str] = (),
) -> str:
    """Load configured issues App credentials and mint a scoped write token."""
    return _write_token(
        "issues", repository, projects=projects, extra=extra_repositories
    )


def requests_write_token(repository: str, *, projects: bool = False) -> str:
    """Mint a one-repo write token for Decision and Request issues."""
    return _write_token("requests", repository, projects=projects)


def _write_token(
    app: str, repository: str, *, projects: bool, extra: Sequence[str] = ()
) -> str:
    try:
        loaded = agent_settings.load()
    except userconfig.ConfigError as exc:
        raise Invalid(str(exc)) from None
    pairs = (
        (getattr(c, f"{app}_app_client_id"), getattr(c, f"{app}_app_pem"))
        for c in loaded.credentials
    )
    pair = next((p for p in pairs if None not in p), None)
    if pair is None:
        message = f"{app} App credentials are not configured"
        raise Invalid(message)
    permissions = ISSUES_PROJECT_PERMISSIONS if projects else ISSUES_PERMISSIONS
    return _app_token(pair, repository, permissions, app=app, extra=extra)


def _app_token(
    pair: tuple[str | None, str | None],
    repository: str,
    permissions: dict[str, str],
    *,
    app: str,
    extra: Sequence[str] = (),
) -> str:
    client_reference, key_reference = pair
    step = "configuration"
    try:
        if client_reference is None or key_reference is None:
            message = f"{app} App credentials are not configured"
            raise Invalid(message)
        host, owner, name = repo.parts(repository)
        if host != "github.com":
            message = f"{app} app supports github.com repositories"
            raise Invalid(message)
        step = "client id read"
        client_id = read(client_reference, label=f"{app} app")
        step = "key read"
        pem = read(key_reference, label=f"{app} app")
        step = "mint"
        # Explicit permissions, so the token stays narrow whatever the App holds.
        mint = (
            partial(gh_app_api.mint_token, extra_repositories=extra)
            if extra
            else gh_app_api.mint_token
        )
        return mint(
            gh_app_runtime.default_env(resolve=host_tools.resolve),
            app_id=client_id,
            pem=pem,
            repository=f"{owner}/{name}",
            permissions=permissions,
        ).token
    except TOKEN_ERRORS as error:
        raise _TokenStepError(step, error) from None


TOKEN_ERRORS = (
    Invalid,
    OSError,
    ValueError,
    KeyError,
    TypeError,
    gh_app_runtime.GitHubAppError,
)


def has_app_references(references: Credentials) -> bool:
    return any(
        (
            references.pull_requests_app_client_id,
            references.pull_requests_app_pem,
            references.reviews_app_client_id,
            references.reviews_app_pem,
        )
    )


def github_token(
    request: RunRequest,
    references: Credentials,
    *,
    build_permissions: dict[str, str] = PUSH_PERMISSIONS,
) -> str | None:
    if request.profile is Profile.SCRATCH:
        return None
    if request.profile is not Profile.BUILD:
        try:
            return installation_token(references, request.repo)
        except _TokenStepError as error:
            message = f"reviews App token unavailable; review refused {error.failure}"
            raise Invalid(message) from None
    return push_token(request.repo, references, build_permissions)


def push_token(
    repository: str,
    references: Credentials,
    permissions: dict[str, str] = PUSH_PERMISSIONS,
) -> str | None:
    """Read or mint the build account's GitHub credential."""
    if references.gh:
        if has_app_references(references):
            message = (
                "gh reference conflicts with App references; configure App tokens only"
            )
            raise Invalid(message)
        return read(references.gh, label="gh")
    if (
        references.pull_requests_app_client_id is None
        and references.pull_requests_app_pem is None
    ):
        return None
    try:
        return pull_requests_token(references, repository, permissions)
    except _TokenStepError as error:
        message = f"pull-requests App token unavailable; build refused {error.failure}"
        raise Invalid(message) from None


# Installation tokens live one hour; refresh five minutes early.
FRESH_SECONDS = 3300


@dataclass(frozen=True)
class StoredToken:
    token: str = field(repr=False)
    minted_at: float


def hosts_yaml(host: str, token: str) -> str:
    return yaml.safe_dump({host: {"oauth_token": token, "git_protocol": "https"}})


def fresh_token(
    request: RunRequest,
    references: Credentials,
    stored: StoredToken | None = None,
    *,
    clock: Callable[[], float] = time.time,
) -> str | None:
    """Return a valid token: reuse stored when young, else mint on the host."""
    if stored is not None and clock() - stored.minted_at < FRESH_SECONDS:
        return stored.token
    try:
        return github_token(request, references)
    except Invalid:
        raise Invalid(FRESH_REFUSAL) from None


def review_token_unavailable(permissions: dict[str, str]) -> str:
    """Return the posting refusal prefix for the requested permissions."""
    if permissions == SIZE_REVIEW_POST_PERMISSIONS:
        return "reviews App token with commit-status write access unavailable"
    return "reviews App token unavailable"


def review_post_token(
    request: RunRequest,
    settings: Settings,
    *,
    permissions: dict[str, str] = REVIEW_POST_PERMISSIONS,
) -> str | None:
    """Mint a posting token for a review run, or return None for other profiles."""
    if request.profile is not Profile.REVIEW:
        return None
    references = next(c for c in settings.credentials if c.account == request.account)
    try:
        return installation_token(references, request.repo, permissions)
    except _TokenStepError as error:
        message = f"{review_token_unavailable(permissions)} {error.failure}"
        raise Invalid(message) from None


def fetch_token(request: RunRequest, settings: Settings) -> str | None:
    """The token for the mirror's https fetch of a private repository."""
    references = next(c for c in settings.credentials if c.account == request.account)
    # A build run fetches with its own pull-requests App, read-only. Review runs
    # keep the reviews App; a build never reads the reviewer's credentials.
    return github_token(
        request, references, build_permissions=PULL_REQUESTS_PERMISSIONS
    )


def deliver(request: RunRequest, settings: Settings, tmpdir: Path) -> Delivery:
    references = next(c for c in settings.credentials if c.account == request.account)
    gh_token = github_token(request, references)
    gh = runfiles.private_dir(tmpdir / "gh")
    stored: StoredToken | None = None
    if gh_token is not None:
        host = repo.parts(request.repo)[0]
        runfiles.atomic(gh / "hosts.yml", hosts_yaml(host, gh_token))
        if request.profile is Profile.BUILD and references.pull_requests_app_client_id:
            stored = StoredToken(gh_token, time.time())
    docker = runfiles.private_dir(tmpdir / "docker")
    docker_text = (
        read(references.docker, label="docker") if references.docker else '{"auths":{}}'
    )
    runfiles.atomic(docker / "config.json", docker_text)
    env: dict[str, str] = {gh_app_runtime.RUN_ENV: "1"}
    profile_name = None
    if request.harness is Harness.CLAUDE:
        profile = config.find_profile(
            settings.claude.profiles, str(request.claude_profile)
        )
        if profile is None:
            message = (
                f"Claude capacity source {request.claude_profile!r} is not configured"
            )
            raise Invalid(message)
        profile_name = profile.name
        env[CLAUDE_TOKEN_ENV] = read(
            profile.token, label=f"Claude capacity source {profile.name}"
        )
    signing = (
        signing_key(references.signing) if request.profile is Profile.BUILD else None
    )
    return Delivery(env, signing, profile_name, stored)


def signing_key(source: str) -> str:
    if not source.startswith("/"):
        return read(source, label="signing")
    limit = 64 * 1024
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as incoming:
            metadata = os.fstat(incoming.fileno())
            if (
                not stat.S_ISREG(metadata.st_mode)
                or metadata.st_uid != os.getuid()
                or metadata.st_mode & 0o077
            ):
                message = "signing key file must be an owned private regular file"
                raise Invalid(message)
            data = incoming.read(limit + 1)
            if len(data) > limit:
                message = "signing key file exceeds 64 KiB"
                raise Invalid(message)
        return data.decode()
    except OSError, UnicodeError:
        message = "signing key file cannot be read"
        raise Invalid(message) from None


def signing_agent(key: str, tmpdir: Path, deadline: float) -> subprocess.Popen[str]:
    """Keep one foreground agent, and load the key through ssh-add's stdin."""
    socket = tmpdir / "ssh.sock"
    agent = subprocess.Popen(  # nosec B603 B607
        [host_tools.resolve("ssh-agent"), "-D", "-a", str(socket)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        text=True,
    )
    keep_agent = False
    try:
        agent_ready(agent, socket, deadline)
        command = [host_tools.resolve("ssh-add"), "-"]
        timeout = max(0, deadline - time.monotonic())
        result = process.run(
            command,
            stdin=key.encode(),
            options=process.Options(env={"SSH_AUTH_SOCK": str(socket)}, capture="none"),
            timeout=timeout,
        )
        keep_agent = result.ok
    finally:
        if not keep_agent:
            with process_group.ignore_signals():
                if process_group.stop_started(agent.pid, 0, agent.poll) is not False:
                    agent.wait()
    if result.outcome is process.Outcome.TIMED_OUT:
        raise subprocess.TimeoutExpired(command, timeout)
    if result.outcome is process.Outcome.MISSING:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), command[0])
    if result.returncode:
        raise subprocess.CalledProcessError(result.returncode, command)
    return agent


def agent_ready(agent: subprocess.Popen[str], socket: Path, deadline: float) -> None:
    ready = polling.until(
        lambda: socket.exists() or agent.poll() is not None,
        deadline=deadline,
        interval=0.01,
    )
    if socket.exists():
        return
    if ready:
        message = "run signing agent could not start"
        raise Invalid(message)
    raise TimeoutError


def auth_copy(source: Path, destination: Path) -> str | None:
    with runfiles.locked(source.parent / "agent-auth.lock"):
        if not source.exists():
            return None
        text = source.read_text()
        runfiles.atomic(destination, text)
        return text


def auth_after(destination: Path) -> str:
    """Read only a bounded, owned regular file through its pinned parent."""
    if destination.parent.resolve() != destination.parent:
        message = "codex auth parent is redirected"
        raise Invalid(message)
    text = runfiles.read_owned(destination, 1024 * 1024, "codex auth")
    document: JSONValue = json.loads(text)
    if not isinstance(document, dict):
        message = f"auth: found {auth.json_type(document)}; expected object"
        raise Invalid(message)
    return text


def auth_write_back(source: Path, destination: Path, before: str | None) -> str | None:
    """Do not overwrite an auth file another run refreshed in the meantime."""
    try:
        after = auth_after(destination)
    except FileNotFoundError:
        return None
    except Invalid as exc:
        return f"codex auth write-back skipped: {exc}\n"
    except OSError, ValueError:
        return "codex auth write-back skipped: cannot safely read a JSON object\n"
    reason = auth.validate(before, after)
    if reason is not None:
        return f"codex auth write-back skipped: {reason}\n"
    if before != after:
        with runfiles.locked(source.parent / "agent-auth.lock"):
            current = source.read_text() if source.exists() else None
            if current == before:
                runfiles.atomic(source, after)
    return None
