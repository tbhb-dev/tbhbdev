# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Record Claude sessions, shell commands and edits from hooks."""

import time
lazy from collections.abc import Mapping
lazy from pathlib import Path

from tbhbdev.identity import commands as shell_commands
from tbhbdev.identity import sessions
from tbhbdev.identity.claude.commands import (
    finish_command,
    record_command,
    update_newest,
    writable_stores,
)
from tbhbdev.identity.claude.logs import main_model, transcript_model
from tbhbdev.identity.claude.payload import (
    CLAUDE_EDIT_TOOLS,
    SWITCH,
    edit_paths_from_bash,
)
from tbhbdev.identity.claude.transcript import child_transcript, real_model
from tbhbdev.identity.models import (
    CLAUDE,
    SLUGS,
    Ident,
    Seen,
    clean_value,
    make_ident,
    surface,
    version,
)
from tbhbdev.identity.payload import parse_stdin, tool_input_of
from tbhbdev.identity.receipts import write_edit
from tbhbdev.identity.records import as_str, first_str, sha256_64
from tbhbdev.identity.sessions import load_record, start_fields, write_record
from tbhbdev.identity.trailers import utc
from tbhbdev.support.hook_input import hook_cwd
lazy from tbhbdev.support.json import JSON


def record_child(data: JSON, effort: str | None) -> str:
    """Record a Claude subagent from hook stdin; return its agent hash."""
    agent, root = sha256_64(data["agent_id"]), sha256_64(data["session_id"])
    transcript = child_transcript(data)
    cwd = hook_cwd(data)
    write_record(
        agent,
        {
            "harness": SLUGS[CLAUDE],
            "root": root,
            "model": transcript_model(transcript),
            "effort": effort,
            "transcript": transcript,
        },
        cwd,
        start_fields(agent, root, cwd),
    )
    return agent


def claude_ident(data: JSON, env: Mapping[str, str]) -> Ident:
    """The identity of the Claude agent (main or subagent) behind a tool hook."""
    root = sha256_64(data["session_id"])
    agent = data.get("agent_id")
    effort = parse_stdin(data)[2]
    rec = load_record(root, hook_cwd(data))
    if agent:
        model, sub = transcript_model(child_transcript(data)), sha256_64(agent)
    else:
        # The transcript tail can hold no assistant entry (after a large tool
        # result), so the main agent falls back to its session record.
        model = transcript_model(data.get("transcript_path")) or main_model(rec)
        sub = None
    ver = version(CLAUDE, env) or rec.get("version")
    return make_ident(CLAUDE, root, Seen(ver, model, effort, surface(CLAUDE, env)), sub)


def write_bash_edits(
    data: JSON, env: Mapping[str, str], cmd: object, cwd: Path | None
) -> None:
    """Edit receipts for the paths in a Bash result, unless git only moved them."""
    paths = edit_paths_from_bash(data.get("tool_response"))
    if paths and not shell_commands.moves_work_tree(cmd):
        ident = claude_ident(data, env)
        for path in paths:
            write_edit(ident, path, cwd)


def handle_claude_bash(
    event: str,
    data: JSON,
    env: Mapping[str, str],
    agent: str | None,
    *,
    user_only: bool = False,
) -> None:
    """Bash command records, plus edit receipts when Claude reports a bash edit."""
    root, cwd = sha256_64(data["session_id"]), hook_cwd(data)
    tool_input = tool_input_of(data)
    cmd = tool_input.get("command")
    if event == "PreToolUse":
        record_command(root, agent, cmd, cwd)
        return
    response = data.get("tool_response")
    task = (
        as_str(response.get("backgroundTaskId")) if isinstance(response, dict) else None
    )
    if task:
        # A command moved to the background (run_in_background, or past its
        # timeout) is still running, and no later event says when it ends.
        # Its record stays pending, and its task's output file matches its
        # processes at any age.
        stores = writable_stores(cwd, user_only=user_only)
        update_newest(root, cmd, agent, {"task": task}, stores)
    else:
        finish_command(root, cmd, agent, cwd, user_only=user_only)
    if event == "PostToolUse" and not user_only:
        write_bash_edits(data, env, cmd, cwd)


def claude_main_record(root: str, data: JSON, env: Mapping[str, str]) -> JSON:
    """The main session's known fields, including a switch ahead of its reply."""
    # A switch is kept apart from the transcript's model, which trails it
    # until the next reply, so a later hook never overwrites it.
    switched = (
        real_model(data.get("to_model"))
        if data.get("hook_event_name") == SWITCH
        else None
    )
    raw_version = version(CLAUDE, env)
    cleaned = clean_value(raw_version)
    rec = {
        "harness": f"{SLUGS[CLAUDE]}:{cleaned}" if cleaned else None,
        "root": root,
        "version": raw_version,
        "model": transcript_model(data.get("transcript_path")),
        "effort": parse_stdin(data)[2],
        "transcript": as_str(data.get("transcript_path")),
        "payload_model": real_model(first_str(data, "model", "modelName")),
        "switch_model": switched,
        "switch_at": time.time() if switched else None,
    }
    return {k: v for k, v in rec.items() if v}


def finish_user_only(data: JSON, env: Mapping[str, str], agent: str | None) -> None:
    """Finish the user-store record of a Bash command that has just ended."""
    event = data.get("hook_event_name")
    if (
        data.get("tool_name") == "Bash"
        and isinstance(event, str)
        and event in {"PostToolUse", "PostToolUseFailure"}
    ):
        handle_claude_bash(event, data, env, agent, user_only=True)


def handle_claude(
    data: JSON, env: Mapping[str, str], *, user_only: bool = False
) -> None:
    """Record a Claude hook, or just its main session in the user's store."""
    event, tool = data.get("hook_event_name"), data.get("tool_name")
    if user_only and data.get("agent_id"):
        finish_user_only(data, env, sha256_64(data["agent_id"]))
        return
    effort = parse_stdin(data)[2]
    agent = None
    if data.get("agent_id"):
        agent = record_child(data, effort)
    else:
        root = sha256_64(data["session_id"])
        rec = claude_main_record(root, data, env)
        once = {"harness": SLUGS[CLAUDE]}
        if user_only:
            sessions.write_user_record(
                root, rec, {**once, "started_at": utc(time.time())}
            )
            # A command begun outside any repository can end inside one, as
            # `git init` does, so its user record must still be finished.
            finish_user_only(data, env, None)
            return
        cwd = hook_cwd(data)
        write_record(root, rec, cwd, {**once, **start_fields(root, root, cwd)})
    if tool == "Bash" and event in {"PreToolUse", "PostToolUse", "PostToolUseFailure"}:
        handle_claude_bash(event, data, env, agent)
    elif event == "PostToolUse" and tool in CLAUDE_EDIT_TOOLS:
        tool_input = tool_input_of(data)
        file_path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if file_path:
            write_edit(claude_ident(data, env), file_path, hook_cwd(data))
