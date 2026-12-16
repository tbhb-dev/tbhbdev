"""Find GitHub App installations and exchange JWTs for scoped tokens."""

import re
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

import httpx2

from tbhbdev.gh_app.runtime import GitHubAppError
from tbhbdev.gh_app.signing import sign_in_memory
from tbhbdev.support.github import auth as github_auth
from tbhbdev.support.github import rest as github_rest
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Callable, Mapping, Sequence

    from tbhbdev.gh_app.runtime import Env

# A run this long of token characters in a failure message may be a credential.
SECRET_LIKE = re.compile(r"[A-Za-z0-9_.~+/=-]{20,}")
API = github_rest.ROOT
TIMEOUT = github_rest.APP.timeout
MINT_FAILURE = "GitHub App token mint failed"


class InstallationMissingError(GitHubAppError):
    """Neither the repository nor its owner has an installation."""


class CachedInstallationMissingError(GitHubAppError):
    """A supplied installation id returned 404."""


class TokenResponseError(GitHubAppError):
    """The token endpoint returned an unsuccessful HTTP status."""

    def __init__(self, message: str, status_code: int) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass(frozen=True)
class Minted:
    token: str = field(repr=False)
    expires_at: int


def lookup_paths(repo: str) -> list[str]:
    if "/" not in repo:
        return [f"/orgs/{repo}/installation"]
    owner = repo.partition("/")[0]
    return [f"/repos/{repo}/installation", f"/orgs/{owner}/installation"]


def token_body(
    repo: str,
    *,
    all_repos: bool,
    permissions: Mapping[str, str] | tuple[tuple[str, str], ...] = (),
    extra_repositories: Sequence[str] = (),
) -> JSON:
    owner, _, name = repo.partition("/")
    names = [name] + [
        extra_name
        for other in extra_repositories
        for extra_owner, sep, extra_name in (other.partition("/"),)
        if sep and extra_owner == owner and extra_name
    ]
    body: JSON = {} if all_repos else {"repositories": list(dict.fromkeys(names))}
    if permissions:
        body["permissions"] = dict(permissions)
    return body


def json_object(response: httpx2.Response) -> JSON:
    try:
        payload = response.json()
    except ValueError:
        return {}
    return payload if isinstance(payload, dict) else {}


def detail(payload: JSON) -> str:
    """GitHub's own `message` field, minus anything that looks like a credential."""
    reason = payload.get("message")
    if not isinstance(reason, str) or not reason:
        return "no message"
    return SECRET_LIKE.sub("[redacted]", reason)


def installation_id(response: httpx2.Response) -> int | None:
    found = json_object(response).get("id")
    if response.status_code != httpx2.codes.OK or not isinstance(found, int):
        return None
    return found


def expiry(value: object) -> int | None:
    """The epoch an ISO 8601 VALUE with a zone names, or None."""
    if not isinstance(value, str):
        return None
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        return None
    return None if moment.tzinfo is None else int(moment.timestamp())


def parse_token(payload: JSON) -> Minted:
    """The token and its expiry in GitHub's reply.

    Raises:
        GitHubAppError: The reply lacks either. The message quotes GitHub's own
            `message` field and nothing else.
    """
    token = payload.get("token")
    epoch = expiry(payload.get("expires_at"))
    if isinstance(token, str) and github_auth.is_token(token) and epoch is not None:
        return Minted(token, epoch)
    message = f"GitHub did not return a token: {detail(payload)}"
    raise GitHubAppError(message)


def find_installation(client: httpx2.Client, repo: str) -> int | None:
    """The installation of the repository, or else of its owner.

    Only a 404 moves on to the owner.

    Raises:
        GitHubAppError: GitHub answered a lookup with anything else but an id.
    """
    for path in lookup_paths(repo):
        response = client.get(path)
        if response.status_code == httpx2.codes.NOT_FOUND:
            continue
        ident = installation_id(response)
        if ident is None:
            message = (
                f"the installation lookup failed with status {response.status_code}: "
                f"{detail(json_object(response))}"
            )
            raise GitHubAppError(message)
        return ident
    return None


def github_client(
    bearer: str, *, transport: httpx2.BaseTransport | None = None
) -> httpx2.Client:
    """A GitHub API client that sends BEARER and ignores the proxy environment."""
    return github_rest.client(github_rest.APP, bearer, transport=transport)


def exchange_token(  # noqa: PLR0913  # Optional installation cache seams.
    env: Env,
    repository: str,
    jwt: str,
    body: JSON,
    *,
    known_installation: int | None = None,
    installation_found: Callable[[int], None] | None = None,
) -> Minted:
    try:
        with github_client(jwt, transport=env.transport) as client:
            ident = known_installation
            if ident is None:
                ident = find_installation(client, repository)
            if ident is None:
                raise InstallationMissingError
            if installation_found is not None:
                installation_found(ident)
            reply = client.post(
                f"/app/installations/{ident}/access_tokens",
                json=body,
            )
    except httpx2.HTTPError as exc:
        message = f"the GitHub request failed: {type(exc).__name__}"
        raise GitHubAppError(message) from None
    if known_installation is not None and reply.status_code == httpx2.codes.NOT_FOUND:
        raise CachedInstallationMissingError
    payload = json_object(reply)
    if not reply.is_success:
        message = f"GitHub did not return a token: {detail(payload)}"
        raise TokenResponseError(message, reply.status_code)
    return parse_token(payload)


def mint_token(  # noqa: PLR0913  # Explicit credentials and installation cache.
    env: Env,
    *,
    app_id: str,
    pem: str,
    repository: str,
    permissions: Mapping[str, str],
    known_installation: int | None = None,
    installation_found: Callable[[int], None] | None = None,
    extra_repositories: Sequence[str] = (),
) -> Minted:
    """Mint a token with explicit scope, keeping the key and token in memory.

    REPOSITORY names OWNER/REPO, or just OWNER for organization permissions.

    Raises:
        GitHubAppError: Permissions, signing or the token exchange failed.
    """
    if not permissions or any(
        value not in {"read", "write"} for value in permissions.values()
    ):
        message = "permissions must be nonempty and contain only read or write"
        raise GitHubAppError(message)
    jwt = sign_in_memory(env, app_id, pem)
    body = token_body(
        repository,
        all_repos="/" not in repository,
        permissions=permissions,
        extra_repositories=extra_repositories,
    )
    try:
        return exchange_token(
            env,
            repository,
            jwt,
            body,
            known_installation=known_installation,
            installation_found=installation_found,
        )
    except InstallationMissingError:
        raise InstallationMissingError(MINT_FAILURE) from None
    except CachedInstallationMissingError:
        raise
    except TokenResponseError as exc:
        raise TokenResponseError(MINT_FAILURE, exc.status_code) from None
    except GitHubAppError:
        # An API error may echo a credential in its message field.
        raise GitHubAppError(MINT_FAILURE) from None
