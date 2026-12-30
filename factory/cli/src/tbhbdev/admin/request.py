"""Apply policy and audit bounded REST calls with uncached restricted tokens."""

import json
import os
import re
import stat
import tomllib
from dataclasses import dataclass, field, replace
from http import HTTPStatus
from importlib.resources import files
from typing import cast
lazy from pathlib import Path

import httpx2

from tbhbdev import secrets
from tbhbdev.admin import approvals
from tbhbdev.admin.audit import Audit, RefusedError, record
from tbhbdev.admin.environment import (
    Environment,
    json_list,
    weakens_environment,
    whole_number,
)
from tbhbdev.admin.policy import deployment, paths, rules, ruleset, webhook
from tbhbdev.gh_app import api as gh_app_api
from tbhbdev.gh_app import runtime as gh_app_runtime
from tbhbdev.support.base_dirs import load_base_dirs
from tbhbdev.support.github import tls as github_tls
lazy from tbhbdev.support.json import JSON

MAX_RESPONSE = 1024 * 1024
HTTP_OK = 200
HTTP_NOT_FOUND = 404
APP_INSTALLATIONS = rules.Decision(
    allowed=True,
    code="allowed",
    path=f"/orgs/{rules.OWNER}/installations?per_page=100",
    permission="organization_administration",
)
ORG_PACKAGES = rf"/orgs/{paths.PART}/packages"
MAIN_BRANCH = {"name": "main", "type": "branch"}
AUTHORIZATION = "Authorization"
TOKEN_PERMISSION_NAMES = {
    "organization_issue_fields": "issue_fields",
    "organization_issue_types": "issue_types",
}
HEADERS = {
    "Accept": "application/vnd.github+json",
    "X-GitHub-Api-Version": "2022-11-28",
    "Content-Type": "application/json",
}
SENSITIVE = re.compile(
    r"-----BEGIN [^-]*PRIVATE KEY-----.*?-----END [^-]*PRIVATE KEY-----"
    r"|eyJ[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+",
    re.DOTALL,
)


@dataclass(frozen=True)
class Settings:
    app: str = "tbhb-dev-admin"
    item: str | None = None
    vault: str | None = None
    app_id: str = "5733271"
    protected: frozenset[str] | None = frozenset()


@dataclass(frozen=True)
class Runtime:
    audit: Audit
    env: gh_app_runtime.Env = field(repr=False)
    marker: Path
    settings: Settings = Settings()


def default_runtime() -> Runtime:
    root = load_base_dirs().state_home
    directory = root / "tbhb/admin-app"
    return Runtime(
        Audit(directory), gh_app_runtime.default_env(), marker=directory / "enabled"
    )


def scope(decision: rules.Decision, method: str) -> tuple[str, dict[str, str]]:
    if decision.path == "/graphql":
        return rules.OWNER, {decision.permission: "write"}
    parts = decision.path.split("/")
    target = "/".join(parts[2:4]) if parts[1] == "repos" else parts[2]
    permission = (
        "metadata"
        if method == "GET" and re.fullmatch(paths.REPO, decision.path)
        else TOKEN_PERMISSION_NAMES.get(decision.permission, decision.permission)
    )
    return target, {permission: "read" if method == "GET" else "write"}


def package_query(method: str, target: str) -> str:
    """GitHub needs a package type on the org listing; only containers are read."""
    listing = method == "GET" and re.fullmatch(ORG_PACKAGES, target)
    return "?package_type=container" if listing else ""


def enabled(marker: Path) -> bool:
    try:
        info = marker.lstat()
    except OSError:
        return False
    return stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid()


def private_key(runtime: Runtime) -> str:
    """Read the key only on the host that opted in, never with a caller credential.

    ``marker`` is the file that ops creates on the one host that uses the App.
    Every runtime names one, so a missing marker refuses.
    """
    settings = runtime.settings
    if not enabled(runtime.marker) or settings.vault is None or settings.item is None:
        msg = "credential_unavailable"
        raise RefusedError(msg)
    try:
        reader: gh_app_runtime.Reader = runtime.env.store()
        key = reader.read(f"op://{settings.vault}/{settings.item}/private_key")
    except secrets.SecretsError:
        msg = "credential_unavailable"
        raise RefusedError(msg) from None
    if not key.strip():
        msg = "credential_unavailable"
        raise RefusedError(msg)
    return key


def spellings(char: str) -> str:
    """A pattern for CHAR as plain text and as each JSON escape of it."""
    escape = re.escape(json.dumps(char)[1:-1])
    return rf"(?:\\?{re.escape(char)}|(?i:{escape}|\\u{ord(char):04x}))"


def redact(text: str, token: str, key: str, secret: str = "") -> str:
    if secret:
        text = re.sub("".join(map(spellings, secret)), "[redacted]", text)
    return SENSITIVE.sub(
        "[redacted]", text.replace(token, "[redacted]").replace(key, "[redacted]")
    )


def send(
    runtime: Runtime,
    method: str,
    path: str,
    body: bytes,
    access: tuple[str, dict[str, str]],
) -> tuple[int, str, bool]:
    target, permissions = access
    key = private_key(runtime)
    try:
        minted = gh_app_api.mint_token(
            runtime.env,
            app_id=runtime.settings.app_id,
            pem=key,
            repository=target,
            permissions=permissions,
        )
        with (
            httpx2.Client(
                base_url=gh_app_api.API,
                transport=runtime.env.transport,
                timeout=gh_app_api.TIMEOUT,
                follow_redirects=False,
                trust_env=False,
                verify=github_tls.public_roots(),
                headers={
                    AUTHORIZATION: f"Bearer {minted.token}",
                    **HEADERS,
                },
            ) as client,
            client.stream(method, path, content=body) as response,
        ):
            data = bytearray()
            for chunk in response.iter_bytes():
                data.extend(chunk)
                if len(data) > MAX_RESPONSE:
                    msg = "response_too_large"
                    raise RefusedError(msg)
            if response.is_redirect:
                msg = "redirect_refused"
                raise RefusedError(msg)
            text = data.decode(errors="replace")
            redacted = redact(text, minted.token, key, webhook.secret(body))
            return response.status_code, redacted, redacted != text
    except gh_app_api.TokenResponseError as exc:
        msg = f"request_failed (HTTP {exc.status_code})"
        raise RefusedError(msg) from None
    except gh_app_runtime.GitHubAppError, httpx2.HTTPError:
        msg = "request_failed"
        raise RefusedError(msg) from None


def existing_environment(
    runtime: Runtime, path: str, reason: str
) -> Environment | None:
    """The environment's reviewers, branch policy and wait timer; None when new."""
    status, text = call(runtime, "GET", path, None, reason)
    if status == HTTP_NOT_FOUND:
        return None
    if status != HTTP_OK:
        msg = "environment_unreadable"
        raise RefusedError(msg)
    try:
        data = json.loads(text)
        rules = json_list(data["protection_rules"])
        reviewers = frozenset(
            (who["type"], whole_number(who["reviewer"]["id"]))
            for rule in rules
            if rule["type"] == "required_reviewers"
            for who in json_list(rule["reviewers"])
        )
        # A body can't carry wait_timer, so a PUT resets the timer to 0 and an
        # environment without a wait_timer rule has none to lose.
        timer = max(
            (
                whole_number(rule["wait_timer"])
                for rule in rules
                if rule["type"] == "wait_timer"
            ),
            default=0,
        )
        return Environment(reviewers, data["deployment_branch_policy"], timer)
    except ValueError, KeyError, TypeError, RecursionError:
        msg = "environment_unreadable"
        raise RefusedError(msg) from None


def internal_call(
    runtime: Runtime,
    method: str,
    decision: rules.Decision,
    reason: str,
    body: bytes = b"",
) -> tuple[int, str, bool]:
    """Audit a fixed follow-up request before using its scoped credentials."""
    entry = record(method, decision, reason, body, decision.path)
    runtime.audit.append(entry)
    try:
        result = send(runtime, method, decision.path, body, scope(decision, method))
    except RefusedError as exc:
        runtime.audit.append({**entry, "phase": "after", "code": str(exc)})
        raise
    runtime.audit.append({**entry, "phase": "after", "status": result[0]})
    return result


def verified_release_app_id(
    runtime: Runtime, path: str, body: object, reason: str
) -> int | None:
    """Match a candidate bypass actor against GitHub's installation list."""
    # The caller already checked that the body is an object or absent.
    payload = cast("JSON", body or {})
    app_id = ruleset.release_creation_actor(path, payload)
    if app_id is None:
        return None
    status, text, redacted = internal_call(runtime, "GET", APP_INSTALLATIONS, reason)
    if status != HTTP_OK or redacted:
        return None
    try:
        apps = json_list(json.loads(text)["installations"])
        matches = any(
            app["app_slug"] == "tbhb-dev-releases"
            and whole_number(app["app_id"]) == app_id
            for app in apps
        )
    except ValueError, KeyError, TypeError, RecursionError:
        return None
    return app_id if matches else None


def branch_policies(environment: str) -> rules.Decision:
    """The fixed branch policy endpoint of a main-only ENVIRONMENT."""
    return rules.Decision(
        allowed=True,
        code="allowed",
        path=f"{environment}/deployment-branch-policies",
        permission="administration",
    )


def keep_environment(runtime: Runtime, path: str, body: object, reason: str) -> bool:
    """Preserve existing guards and report whether to add the main branch policy."""
    # The cast string has no runtime effect, so mutating it changes nothing.
    wanted = deployment.requested_reviewers(
        cast("JSON", body)  # pragma: no mutate
    )
    normalized = rules.normalize(path)
    release = normalized == deployment.RELEASE_ENVIRONMENT and not wanted
    main_only = (
        bool(deployment.MAIN_ONLY_ENVIRONMENT.fullmatch(normalized)) and not wanted
    )
    current = existing_environment(runtime, path, reason)
    if current is None:
        return main_only
    if weakens_environment(current, wanted, check_branches=release, custom=main_only):
        msg = "protection_weakening"
        raise RefusedError(msg)
    if not main_only:
        return False

    status, text, redacted = internal_call(
        runtime, "GET", branch_policies(normalized), reason
    )
    if status == HTTP_NOT_FOUND and current.branches is None:
        # GitHub answers 404 for the policies of an environment with no branch
        # policy at all, which is the same as an empty list.
        return True
    try:
        if status != HTTP_OK or redacted:
            msg = "environment_unreadable"
            raise RefusedError(msg)
        payload = json.loads(text)
        branches = json_list(payload["branch_policies"])
        count = whole_number(payload["total_count"])
        if count == 0 and not branches:
            return True
        if (
            count == 1
            and len(branches) == 1
            and all(branches[0][field] == value for field, value in MAIN_BRANCH.items())
        ):
            return False
    except ValueError, KeyError, TypeError, RecursionError:
        msg = "environment_unreadable"
        raise RefusedError(msg) from None
    msg = "protection_weakening"
    raise RefusedError(msg)


def load_approvals() -> tuple[approvals.Approval, ...]:
    try:
        document = files("tbhbdev.admin").joinpath("approved_changes.toml")
        with document.open("rb") as source:
            return tuple(
                approvals.Approval(**row)
                for row in tomllib.load(source).get("approval", [])
            )
    except OSError, ValueError, TypeError:
        return ()


def read_ruleset(runtime: Runtime, path: str, reason: str) -> object:
    decision = rules.check("GET", path)
    entry = record("GET", decision, reason, b"", path)
    runtime.audit.append(entry)
    try:
        # GitHub only returns bypass actors to a caller with write access.
        status, text, was_redacted = send(
            runtime, "GET", path, b"", scope(decision, "PUT")
        )
    except RefusedError as exc:
        runtime.audit.append({**entry, "phase": "after", "code": str(exc)})
        return None
    runtime.audit.append({**entry, "phase": "after", "status": status})
    if status != HTTP_OK or was_redacted:
        return None
    try:
        return cast("object", json.loads(text))
    except ValueError, RecursionError:
        return None


def ruleset_decisions(
    runtime: Runtime, wire: str, path: str, body: object, reason: str
) -> tuple[str, ...]:
    if not re.fullmatch(rf"{paths.REPO}/rulesets/[0-9]+", path):
        return ()
    entries = approvals.for_path(path, load_approvals())
    if not entries:
        return ()
    current = read_ruleset(runtime, wire, reason)
    return approvals.approved_decisions(path, current, body, entries)


def check_runner_scope(
    runtime: Runtime, method: str, path: str, body: object, reason: str
) -> None:
    """Check the live restrictions and any membership the write retains."""
    putting = deployment.afakt_repository_put(method, path, body)
    if not putting and not deployment.afakt_runner_patch(method, path, body):
        return
    target = deployment.AFAKT_GROUP if putting else path
    group_status, group = call(runtime, "GET", target, None, reason)
    if group_status == HTTP_OK and deployment.afakt_group(group, body):
        if path == deployment.AFAKT_REPOS:
            return
        status, text = call(runtime, "GET", f"{target}/repositories", None, reason)
        if status == HTTP_OK and deployment.afakt_only(text, adding=putting):
            return
    msg = "broad_visibility"
    raise RefusedError(msg)


def call(  # noqa: PLR0913  # Explicit one-call inputs and optional dry run.
    runtime: Runtime,
    method: str,
    path: str,
    body: object,
    reason: str,
    *,
    dry_run: bool = False,
) -> tuple[int, str]:
    """Enforce policy and audit even when called by another subcommand."""
    decision = rules.check(method, path, body, protected=runtime.settings.protected)
    encoded = (
        b""
        if body is None
        else json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    )
    # fold=None survives: None is as falsy as False.
    wire = rules.normalize(path, fold=False)  # pragma: no mutate
    wire += package_query(method, decision.path)
    decisions: tuple[str, ...] = ()
    if not dry_run and method == "POST" and decision.code == "protection_weakening":
        app_id = verified_release_app_id(runtime, decision.path, body, reason)
        decision = rules.check(
            method,
            path,
            body,
            protected=runtime.settings.protected,
            release_app_id=app_id,
        )
    if not dry_run and method == "PUT" and decision.code == "protection_weakening":
        decisions = ruleset_decisions(runtime, wire, decision.path, body, reason)
        if decisions:
            decision = replace(
                decision,
                allowed=True,
                code="allowed",
                permission=rules.permission_for(method, decision.path),
            )
    entry = record(method, decision, reason, encoded, wire)
    if decisions:
        entry["approval_decisions"] = decisions
    runtime.audit.append(entry)
    if not decision.allowed:
        raise RefusedError(decision.code)
    if dry_run:
        return 0, ""
    try:
        check_runner_scope(runtime, method, decision.path, body, reason)
        add_main = (
            method == "PUT"
            and bool(deployment.ENVIRONMENT.fullmatch(decision.path))
            and keep_environment(runtime, wire, body, reason)
        )
        status, response, _ = send(
            runtime, method, wire, encoded, scope(decision, method)
        )
    except RefusedError as exc:
        runtime.audit.append({**entry, "phase": "after", "code": str(exc)})
        raise
    runtime.audit.append({**entry, "phase": "after", "status": status})
    if not add_main or not HTTP_OK <= status < HTTPStatus.MULTIPLE_CHOICES:
        return status, response
    branch_status, branch_response, _ = internal_call(
        runtime,
        "POST",
        branch_policies(decision.path),
        reason,
        json.dumps(MAIN_BRANCH, sort_keys=True, separators=(",", ":")).encode(),
    )
    if HTTP_OK <= branch_status < HTTPStatus.MULTIPLE_CHOICES:
        return status, response
    return branch_status, branch_response
