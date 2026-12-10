"""Organization administration with an enforced policy and durable audit log."""

import http
import json
import re
import sys
from dataclasses import replace
from pathlib import Path
from typing import TYPE_CHECKING
lazy import argparse

from tbhbdev import userconfig
from tbhbdev.admin import provision
from tbhbdev.admin.audit import RefusedError
from tbhbdev.admin.request import Runtime, Settings, call, default_runtime
from tbhbdev.gh_app import args as gh_app_args
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Sequence

USAGE = """usage: {prog} call METHOD PATH [--json FILE|-] --reason TEXT [--dry-run]
       {prog} secret-repos add --org ORG --secret NAME REPO... [--reason TEXT]
       {prog} environment REPO NAME [--reason TEXT]
       {prog} variable REPO NAME VALUE [--env ENV] [--reason TEXT]
       {prog} env-secret REPO ENV NAME --from op://VAULT/ITEM/FIELD [--reason TEXT]
Settings on every command: --app NAME --item NAME --vault NAME --app-id ID
"""
COMPONENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_.-]*")


def parser() -> argparse.ArgumentParser:
    result = gh_app_args.Parser()
    commands = result.add_subparsers(dest="command", required=True)
    direct = commands.add_parser("call")
    direct.add_argument("method")
    direct.add_argument("path")
    direct.add_argument("--json")
    direct.add_argument("--reason", required=True)
    direct.add_argument("--dry-run", action="store_true")
    repositories = commands.add_parser("secret-repos")
    repositories.add_argument("action", choices=["add"])
    repositories.add_argument("--org", required=True)
    repositories.add_argument("--secret", required=True)
    repositories.add_argument("repos", nargs="+")
    repositories.add_argument("--reason", default="add repositories to selected secret")
    environment = commands.add_parser("environment")
    environment.add_argument("repo")
    environment.add_argument("name")
    variable = commands.add_parser("variable")
    variable.add_argument("repo")
    variable.add_argument("name")
    variable.add_argument("value")
    variable.add_argument("--env")
    env_secret = commands.add_parser("env-secret")
    env_secret.add_argument("repo")
    env_secret.add_argument("env")
    env_secret.add_argument("name")
    env_secret.add_argument("--from", dest="source", required=True)
    for command, reason in (
        (environment, "create environment"),
        (variable, "set variable"),
        (env_secret, "set environment secret"),
    ):
        command.add_argument("--reason", default=reason)
    for command in (direct, repositories, environment, variable, env_secret):
        command.add_argument("--app", default=Settings.app)
        command.add_argument("--item")
        command.add_argument("--vault")
        command.add_argument("--app-id", default=Settings.app_id)
    return result


def body_from(source: str | None) -> object:
    if source is None:
        return None
    try:
        text = sys.stdin.read() if source == "-" else Path(source).read_text()
        return json.loads(text)
    except OSError, ValueError:
        msg = "invalid_body"
        raise RefusedError(msg) from None


def json_call(runtime: Runtime, path: str, reason: str) -> JSON:
    status, text = call(runtime, "GET", path, None, reason)
    try:
        payload = json.loads(text)
    except ValueError:
        msg = "invalid_response"
        raise RefusedError(msg) from None
    if status != http.HTTPStatus.OK or not isinstance(payload, dict):
        msg = "invalid_response"
        raise RefusedError(msg)
    return payload


def secret_repos(runtime: Runtime, args: argparse.Namespace) -> int:
    """Select repositories only after checking the secret's visibility."""
    if not all(COMPONENT.fullmatch(name) for name in (args.org, args.secret)):
        msg = "ambiguous_path"
        raise RefusedError(msg)
    base = f"/orgs/{args.org}/actions/secrets/{args.secret}"
    secret = json_call(runtime, base, args.reason)
    if secret.get("visibility") != "selected":
        msg = "secret_not_selected"
        raise RefusedError(msg)
    for repository in args.repos:
        repo = repository if "/" in repository else f"{args.org}/{repository}"
        if (
            not gh_app_args.valid_repo(repo)
            or repo.split("/")[0].lower() != args.org.lower()
        ):
            msg = "repository_mismatch"
            raise RefusedError(msg)
        payload = json_call(runtime, f"/repos/{repo}", args.reason)
        ident = payload.get("id")
        if type(ident) is not int or ident <= 0:
            msg = "invalid_response"
            raise RefusedError(msg)
        status, _ = call(
            runtime, "PUT", f"{base}/repositories/{ident}", None, args.reason
        )
        if status != http.HTTPStatus.NO_CONTENT:
            msg = "request_failed"
            raise RefusedError(msg)
    return 0


def credential_setting(key: str, flag: str | None) -> str:
    if flag is not None:
        return flag
    try:
        return userconfig.string("admin", key)
    except userconfig.ConfigError, OSError, UnicodeError:
        msg = f"Set --{key} or [admin] {key} in {userconfig.path()}."
        raise RefusedError(msg) from None


def protected_repositories() -> frozenset[str] | None:
    try:
        table = userconfig.optional_table("admin")
    except userconfig.ConfigError, OSError, UnicodeError:
        return None
    if table is None or "protected_repositories" not in table:
        return frozenset()
    value = table["protected_repositories"]
    if not isinstance(value, list):
        return None
    entries: list[object] = value
    if not all(isinstance(entry, str) and entry for entry in entries):
        return None
    return frozenset(str(entry).lower() for entry in entries)


def dispatch(runtime: Runtime, args: argparse.Namespace) -> int:
    if not args.reason.strip():
        msg = "reason_required"
        raise RefusedError(msg)
    vault = credential_setting("vault", args.vault)
    item = credential_setting("item", args.item)
    if not all(
        COMPONENT.fullmatch(value) for value in (args.app, item, vault, args.app_id)
    ):
        msg = "invalid_setting"
        raise RefusedError(msg)
    runtime = replace(
        runtime,
        settings=Settings(args.app, item, vault, args.app_id, protected_repositories()),
    )
    handlers = {
        "secret-repos": secret_repos,
        "environment": provision.environment,
        "variable": provision.variable,
        "env-secret": provision.secret,
    }
    if args.command in handlers:
        return handlers[args.command](runtime, args)
    status, text = call(
        runtime,
        args.method,
        args.path,
        body_from(args.json),
        args.reason,
        dry_run=args.dry_run,
    )
    sys.stdout.write(text)
    return int(status >= http.HTTPStatus.BAD_REQUEST)


def main(argv: Sequence[str], prog: str, *, runtime: Runtime | None = None) -> int:
    try:
        args = parser().parse_args(argv)
        return dispatch(runtime or default_runtime(), args)
    except gh_app_args.HelpRequestedError:
        sys.stdout.write(USAGE.format(prog=prog))
        return 0
    except gh_app_args.UsageError:
        sys.stderr.write(USAGE.format(prog=prog))
        return 2
    except RefusedError as exc:
        sys.stderr.write(f"{exc}\n")
        return 3
