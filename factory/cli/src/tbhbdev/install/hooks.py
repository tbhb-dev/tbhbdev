"""Hook registrations for Claude Code, Codex and Antigravity."""

import shlex
from typing import TYPE_CHECKING, cast

if TYPE_CHECKING:
    from tbhbdev.support.json import JSON


MARK = "# tbhbdev install"
MEMORY_PROGRAM = "tbhbdev-next"
AGY_MEMORY_GROUP = "tbhbdev-memory"
AGY_EDITS = (
    "write_file|edit_file|write_to_file|replace_file_content|multi_replace_file_content"
)
AGY_TIMEOUT = 30
AGY_PR_TIMEOUT = 120
HARNESS_TIMEOUT = 10
# Write out the default so the Codex trust hash covers the on-disk command.
CODEX_TIMEOUT = 600


def ours(entry: object) -> bool:
    """Whether a hook handler is one this command wrote."""
    if not isinstance(entry, dict):
        return False
    fields = cast("JSON", entry)  # pragma: no mutate
    text = fields.get("command")
    return isinstance(text, str) and text.endswith(f" {MARK}")


def command(args: str, *, program: str = "tbhbdev") -> str:
    """A marked harness hook command."""
    return f"{shlex.quote(program)} {args} {MARK}"


def handler(args: str, timeout: int | None = None, *, program: str = "tbhbdev") -> JSON:
    """One command hook handler."""
    entry: JSON = {"type": "command", "command": command(args, program=program)}
    if timeout is not None:
        entry["timeout"] = timeout
    return entry


def group(matcher: str | None, *handlers: JSON) -> JSON:
    """A matcher group of handlers, for every tool when `matcher` is None."""
    entry: JSON = {} if matcher is None else {"matcher": matcher}
    entry["hooks"] = list(handlers)
    return entry


def stop_hooks(harness: str, *, program: str = "tbhbdev") -> dict[str, list[JSON]]:
    """The Stop event shared by the user and private run configurations."""
    timeout = {
        "claude": HARNESS_TIMEOUT,
        "codex": CODEX_TIMEOUT,
        "antigravity": AGY_TIMEOUT,
    }
    stop = handler(f"run-stop-hook {harness}", timeout[harness], program=program)
    return {"Stop": [stop if harness == "antigravity" else group(None, stop)]}


def memory_guard(harness: str, timeout: int, *, program: str) -> JSON:
    """The handler that redirects native memory writes to the memory commands."""
    return handler(f"guard memory {harness}", timeout, program=program)


def run_hooks(harness: str, *, program: str = "tbhbdev") -> dict[str, list[JSON]]:
    """A run's private session, Stop and git hook guard registrations.

    The user's own configuration is not loaded in a run, so the guard that
    refuses ``core.hooksPath`` overrides and hook file edits comes from here.
    """
    if harness == "codex":
        guard = group(
            "^Bash$", handler("guard-gh-poll", CODEX_TIMEOUT, program=program)
        )
    else:
        guard = group("Bash", handler("guard-gh-poll", program=program))
    timeout = CODEX_TIMEOUT if harness == "codex" else None
    record = handler(f"identity record {harness}", timeout, program=program)
    return {
        **stop_hooks(harness, program=program),
        "SessionStart": [group(None, record)],
        "PreToolUse": [guard],
    }


def claude_hooks(
    *, memory_program: str | None = MEMORY_PROGRAM
) -> dict[str, list[JSON]]:
    """Claude Code's hooks, the ones the tbhb-dev repositories used to carry."""
    record = handler("identity record claude")
    guard = handler("state-guard", HARNESS_TIMEOUT)
    events = {
        **stop_hooks("claude"),
        "SessionStart": [
            group(
                None,
                handler("install --hook"),
                record,
                guard,
                handler("session-context", HARNESS_TIMEOUT),
            )
        ],
        "SubagentStart": [group(None, record)],
        "PreToolUse": [
            group("Bash|Agent", record),
            group("Bash", handler("guard-gh-pr")),
            group("Bash", handler("guard-op")),
            group("Write|Edit|MultiEdit|NotebookEdit", handler("guard-op")),
            group("Bash", handler("guard-gh-poll")),
            group("Write|Edit|MultiEdit|NotebookEdit", handler("guard-gh-poll")),
            group("Write|Edit|MultiEdit|NotebookEdit|Bash", handler("guard-scripts")),
            group("Bash|Write|Edit", guard),
            group("Bash", handler("guard-gh-config-dir")),
            group("Agent", handler("guard-agent-model")),
        ],
        "PostToolUse": [
            group("Write|Edit|MultiEdit|NotebookEdit|Bash", record),
            group("Write|Edit|MultiEdit", handler("pr hook claude")),
        ],
        "PostToolUseFailure": [group("Bash", record)],
        "PostModelSwitch": [group(None, record)],
    }
    if memory_program is not None:
        events["PreToolUse"].append(
            group(
                "Write|Edit|MultiEdit|NotebookEdit|Bash",
                memory_guard("claude", HARNESS_TIMEOUT, program=memory_program),
            )
        )
    return events


def codex_hooks(
    *, memory_program: str | None = MEMORY_PROGRAM
) -> dict[str, list[JSON]]:
    """Codex's hooks, the ones the tbhb-dev repositories used to carry."""
    record = handler("identity record codex", CODEX_TIMEOUT)
    events = {
        **stop_hooks("codex"),
        "SessionStart": [group(None, record)],
        "SubagentStart": [group(None, record)],
        "PostToolUse": [
            group("apply_patch", record),
            group("apply_patch", handler("pr hook codex", CODEX_TIMEOUT)),
        ],
        "PreToolUse": [
            group("^Bash$", handler("guard-gh-pr", CODEX_TIMEOUT)),
            group("^Bash$", handler("guard-gh-poll", CODEX_TIMEOUT)),
            group("^Bash$", handler("guard-scripts", CODEX_TIMEOUT)),
            group("^apply_patch$", handler("guard-scripts", CODEX_TIMEOUT)),
            group("^(Bash|shell)$", handler("guard-op", CODEX_TIMEOUT)),
            group("apply_patch", handler("guard-op", CODEX_TIMEOUT)),
            group("^Bash$", handler("guard-gh-config-dir", CODEX_TIMEOUT)),
        ],
    }
    if memory_program is not None:
        events["PreToolUse"].append(
            group(
                "^(apply_patch|Bash|shell)$",
                memory_guard("codex", CODEX_TIMEOUT, program=memory_program),
            )
        )
    return events


def agy_hooks(*, memory_program: str | None = MEMORY_PROGRAM) -> JSON:
    """Antigravity's named hook groups, the ones the repositories used to carry."""
    record = handler("identity record antigravity", AGY_TIMEOUT)
    named: JSON = {
        "tbhbdev-run-stop": stop_hooks("antigravity"),
        "tbhbdev-identity": {
            "SessionStart": [handler("identity record antigravity")],
            "PreToolUse": [group("run_command", record)],
            "PostToolUse": [group(AGY_EDITS, record)],
        },
        "tbhbdev-op-account": {
            "PreToolUse": [
                group("run_command", handler("guard-op", AGY_TIMEOUT)),
                group(AGY_EDITS, handler("guard-op", AGY_TIMEOUT)),
            ],
        },
        "tbhbdev-pull-request": {
            "PreToolUse": [group("run_command", handler("guard-gh-pr", AGY_TIMEOUT))],
            "PostToolUse": [
                group(AGY_EDITS, handler("pr hook antigravity", AGY_PR_TIMEOUT))
            ],
        },
        "tbhbdev-gh-poll": {
            "PreToolUse": [group("run_command", handler("guard-gh-poll", AGY_TIMEOUT))],
        },
        "tbhbdev-gh-config-dir": {
            "PreToolUse": [
                group("run_command", handler("guard-gh-config-dir", AGY_TIMEOUT))
            ],
        },
        "tbhbdev-scripts": {
            "PreToolUse": [
                group("run_command|write_file", handler("guard-scripts", AGY_TIMEOUT))
            ],
        },
    }
    if memory_program is not None:
        named[AGY_MEMORY_GROUP] = {
            "PreToolUse": [
                group(
                    f"run_command|add_ad_hoc_note|{AGY_EDITS}",
                    memory_guard("antigravity", AGY_TIMEOUT, program=memory_program),
                )
            ],
        }
    return named
