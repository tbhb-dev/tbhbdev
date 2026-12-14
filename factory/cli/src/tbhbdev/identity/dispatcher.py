# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Dispatch the identity CLI commands and report hook failures."""

import sys
lazy import traceback
lazy from collections.abc import Mapping
lazy from pathlib import Path

lazy from tbhbdev.identity.antigravity.session import record_agy, save_agy_session
lazy from tbhbdev.identity.claude.hooks import handle_claude
lazy from tbhbdev.identity.codex.hooks import handle_codex
lazy from tbhbdev.identity.commit import claims
lazy from tbhbdev.identity.commit import hooks as commit_hooks
lazy from tbhbdev.identity.commit.hooks import trailer_command
lazy from tbhbdev.identity.diagnostics import PROG, hook_failure
lazy from tbhbdev.identity.documents import hooks as document_hooks
lazy from tbhbdev.identity.models import CLAUDE, CODEX, SLUGS, detect
lazy from tbhbdev.identity.payload import parse_stdin
lazy from tbhbdev.identity.records import (
    AttributionError,
    as_str,
    hash_ok,
    hx,
    sha256_64,
)
lazy from tbhbdev.identity.sessions import LAUNCH_FILE
lazy from tbhbdev.identity.storage import read_record, state_dir
lazy from tbhbdev.support.git import in_tbhb_dev
lazy from tbhbdev.support.hook_input import hook_cwd, read_hook_stdin
lazy from tbhbdev.support.model import LAUNCH_VERSION_ENV


def _launch_context(
    state: Path | None, env: Mapping[str, str], *, user_only: bool
) -> tuple[Mapping[str, str], str | None]:
    """Fill LAUNCH_VERSION_ENV from launch.json when absent and return the run hash."""
    if not state or user_only:
        return env, None
    launch = read_record(state / LAUNCH_FILE)
    if not env.get(LAUNCH_VERSION_ENV) and (
        ver := as_str(launch.get("harness_version"))
    ):
        env = {**env, LAUNCH_VERSION_ENV: ver}
    return env, hash_ok(launch.get("run"))


def _check_launch_record(
    harness: str, sid: str | None, state: Path | None, run_hash: str | None
) -> None:
    """Report missing root session prerequisites for a managed launch."""
    if not state or not run_hash:
        return
    if not sid:
        print(f"{PROG} record: missing session id for run {run_hash}", file=sys.stderr)
        return
    sid_hash = sha256_64(sid)
    rec = read_record(state / "sessions" / f"{hx(sid_hash)}.json")
    if rec.get("root") != sid_hash:
        return
    slug = SLUGS[harness]
    recorded = as_str(rec.get("harness"))
    prefix = f"{slug}:"
    if not recorded or not recorded.startswith(prefix) or len(recorded) <= len(prefix):
        print(
            f"{PROG} record: missing {slug} harness version for run {run_hash}",
            file=sys.stderr,
        )


def _record_agy(
    harness: str,
    data: dict[str, object],
    env: Mapping[str, str],
    state: Path | None,
    run_hash: str | None,
) -> None:
    sid, model, effort = parse_stdin(data)
    sid = sid or (detect(env) or (None, None))[1]
    if sid:
        rec = save_agy_session(harness, sid, data, (model, effort), env)
        if rec is not None:
            record_agy(sid, data, rec, env)
    _check_launch_record(harness, sid, state, run_hash)


def cmd_record(harness: str, env: Mapping[str, str]) -> int:
    """Harness hook entry point: persist what the event reveals."""
    if harness not in SLUGS:
        return 0
    data = read_hook_stdin()
    cwd = hook_cwd(data)
    state = state_dir(cwd)
    # A Claude session can later commit in a tbhb-dev clone even when rooted
    # elsewhere. In another owner's repository keep only its main user record:
    # no repository state, commands, edit receipts or subagent records.
    user_only = bool(state and not in_tbhb_dev(cwd))
    if user_only and harness != CLAUDE:
        return 0
    env, run_hash = _launch_context(state, env, user_only=user_only)
    if harness == CODEX:
        handle_codex(data, env)
        if data.get("hook_event_name") == "SessionStart":
            _check_launch_record(
                harness, as_str(data.get("session_id")), state, run_hash
            )
    elif harness == CLAUDE:
        sid = parse_stdin(data)[0]
        if sid:
            handle_claude({**data, "session_id": sid}, env, user_only=user_only)
        if not data.get("agent_id"):
            _check_launch_record(harness, sid, state, run_hash)
    else:
        _record_agy(harness, data, env, state, run_hash)
    return 0


USAGE = (
    "usage: tbhbdev identity record <harness> | trailer <msgfile> [source]"
    " | trailer --dry-run"
    " | consume | check <msgfile> | stamp-docs"
)


def main(argv: list[str], env: Mapping[str, str]) -> int:
    """Dispatch a command line (``argv`` without the program name)."""
    match argv:
        case ["record", harness, *_]:
            return cmd_record(harness, env)
        case ["trailer", msgfile, *rest]:
            return trailer_command(msgfile, rest[0] if rest else None, env)
        case ["consume", *_]:
            return claims.cmd_consume()
        case ["stamp-docs", *_]:
            return document_hooks.cmd_stamp_docs(env)
        case ["check", msgfile, *_]:
            return commit_hooks.cmd_check(msgfile, env)
        case _:
            print(USAGE, file=sys.stderr)
            return 2


def run(argv: list[str], env: Mapping[str, str]) -> int:
    """``main``, reporting any crash as one line on stderr.

    The line names the exception type and where it was raised but not its
    message, which could quote a raw ID from hook input. A crashed ``record``,
    a harness hook, exits 0 so it never blocks the agent; the commit-time
    commands exit 1, so a commit without its identity checked doesn't land.
    """
    try:
        return main(argv, env)
    except AttributionError as exc:
        print(f"{PROG}: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:  # noqa: BLE001 -- every failure becomes one clear line
        where = traceback.extract_tb(exc.__traceback__)[-1]
        message, code = hook_failure(
            argv[0], type(exc).__name__, where.name, where.lineno
        )
        print(message, file=sys.stderr)
        return code
