"""Create environments, variables, and environment secrets through ``call``.

Every request goes through the audited, policy-checked ``request.call``, so
these commands add no write route of their own. A secret is sealed in this
process and only the ciphertext reaches the API, the audit log, and output.
"""

import base64
import binascii
import http
import json
import re
from typing import TYPE_CHECKING

from tbhbdev import secrets
from tbhbdev.admin.audit import RefusedError
from tbhbdev.admin.request import Runtime, call
from tbhbdev.support import sealed_box
from tbhbdev.support.github.repo import valid_repo

if TYPE_CHECKING:
    import argparse

NAME = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")
SECRET_REF = re.compile(r"op://[^/\s]+/[^/\s]+/[^\s]+")
# The one shape the policy accepts for a new environment; the request layer
# keeps an existing environment's reviewers and branch policy.
ENVIRONMENT: dict[str, object] = {
    "reviewers": [],
    "can_admins_bypass": False,
    "deployment_branch_policy": {
        "protected_branches": False,
        "custom_branch_policies": True,
    },
}
SUCCESS = {http.HTTPStatus.OK, http.HTTPStatus.CREATED, http.HTTPStatus.NO_CONTENT}


def target(repo: str, *names: str) -> str:
    if not valid_repo(repo) or not all(NAME.fullmatch(name) for name in names):
        msg = "ambiguous_path"
        raise RefusedError(msg)
    return f"/repos/{repo}"


def finish(status: int) -> int:
    """Zero on success; a refusal carries only the status, never the body."""
    if status in SUCCESS:
        return 0
    message = f"request_failed (HTTP {status})"
    raise RefusedError(message)


def environment(runtime: Runtime, args: argparse.Namespace) -> int:
    """PUT is idempotent: the environment exists afterward, however it began."""
    base = target(args.repo, args.name)
    status, _ = call(
        runtime, "PUT", f"{base}/environments/{args.name}", ENVIRONMENT, args.reason
    )
    return finish(status)


def variable(runtime: Runtime, args: argparse.Namespace) -> int:
    """Update the variable, or create it when the update finds none."""
    base = target(args.repo, args.name, *filter(None, [args.env]))
    base += f"/environments/{args.env}/variables" if args.env else "/actions/variables"
    body = {"name": args.name, "value": args.value}
    status, _ = call(runtime, "PATCH", f"{base}/{args.name}", body, args.reason)
    if status == http.HTTPStatus.NOT_FOUND:
        status, _ = call(runtime, "POST", base, body, args.reason)
    return finish(status)


def public_key(runtime: Runtime, base: str, reason: str) -> tuple[str, bytes]:
    status, text = call(runtime, "GET", f"{base}/public-key", None, reason)
    try:
        payload = json.loads(text)
        key_id, key = payload["key_id"], base64.b64decode(payload["key"], validate=True)
    except ValueError, KeyError, TypeError, binascii.Error:
        key_id, key = "", b""
    if status != http.HTTPStatus.OK or not key_id or len(key) != sealed_box.KEY:
        msg = "invalid_response"
        raise RefusedError(msg)
    return str(key_id), key


def secret(runtime: Runtime, args: argparse.Namespace) -> int:
    """Seal the 1Password field FROM and set it as an environment secret."""
    base = target(args.repo, args.env, args.name)
    if not SECRET_REF.fullmatch(args.source):
        msg = "invalid_secret_reference"
        raise RefusedError(msg)
    base = f"{base}/environments/{args.env}/secrets"
    key_id, key = public_key(runtime, base, args.reason)
    try:
        value = runtime.env.store().read(args.source)
    except secrets.SecretsError:
        value = ""
    if not value:
        msg = "secret_unavailable"
        raise RefusedError(msg)
    sealed = base64.b64encode(sealed_box.seal(value.encode(), key)).decode()
    body = {"encrypted_value": sealed, "key_id": key_id}
    status, _ = call(runtime, "PUT", f"{base}/{args.name}", body, args.reason)
    return finish(status)
