# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Read commands and format guard decisions in the harness payload format."""

from typing import TYPE_CHECKING

from tbhbdev.identity.antigravity.payload import agy_tool
from tbhbdev.run_telemetry.refusals import send_refusal

if TYPE_CHECKING:
    from tbhbdev.repo.location import Json


def command_of(data: Json) -> tuple[str, bool]:
    """(shell command, whether the payload is Antigravity's) from hook stdin."""
    call = data.get("toolCall")
    if isinstance(call, dict):
        args = call.get("args")
        text = args.get("CommandLine") if isinstance(args, dict) else None
        return (text if isinstance(text, str) else ""), True
    inputs = data.get("tool_input")
    text = inputs.get("command") if isinstance(inputs, dict) else None
    return (text if isinstance(text, str) else ""), False


def tool_of(data: Json) -> str:
    """The tool name in a Claude, Codex or Antigravity payload, else `unknown`."""
    try:
        name = agy_tool(data)[0]
    except Exception:  # noqa: BLE001  # a label never breaks a guard
        return "unknown"
    return name if isinstance(name, str) and name else "unknown"


def decision(message: str, *, rule: str, tool: str, antigravity: bool) -> Json:
    """The deny output in the harness's own contract.

    Sends one refusal record naming RULE and TOOL; MESSAGE stays out of it.
    """
    send_refusal(rule, tool)
    if antigravity:
        return {"decision": "deny", "reason": message}
    return {
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": message,
        }
    }
