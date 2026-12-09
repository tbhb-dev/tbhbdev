# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Read fields common to harness hook payloads."""

from tbhbdev.identity.records import as_dict, as_str, first_str
lazy from tbhbdev.support.json import JSON


def parse_stdin(data: JSON) -> tuple[str | None, str | None, str | None]:
    """Hook stdin -> (raw session ID, model, effort); each None if absent."""
    sid = first_str(
        data, "session_id", "sessionId", "conversationId", "conversation_id"
    )
    model = first_str(data, "model", "modelName", "to_model")
    effort = data.get("effort")
    nested = as_dict(effort)
    return sid, model, as_str(nested.get("level") if nested else effort)


def tool_input_of(data: JSON) -> JSON:
    """The hook's ``tool_input`` object, or an empty dict."""
    return as_dict(data.get("tool_input")) or {}
