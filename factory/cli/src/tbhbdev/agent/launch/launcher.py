"""Reading the launching session's name and ID from the harness."""

import os

from tbhbdev.agent.launch.decisions import launcher as rules
from tbhbdev.agent.model import Invalid
from tbhbdev.identity import records, worker_identity
from tbhbdev.support import process

TMUX_TIMEOUT_SECONDS = 5


def session(
    workflow: str | None = None, registered: str | None = None
) -> tuple[str | None, str | None]:
    """The launching session's name and session ID.

    The name is the tmux pane title. With no pane or no title, it is
    `session/<hash>` of the session ID, as commit trailers write the session,
    or None without an ID. With no tmux pane, WORKFLOW names the registered
    worker's launch as `worker/<WORKFLOW>`. REGISTERED is the
    `[agent.worker] path`.

    Raises:
        Invalid: WORKFLOW is given with no pane and the caller isn't a
            descendant of the registered worker.
    """
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
    hashed = f"session/{records.sha256_64(session_id)}" if session_id else None
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        if workflow is None:
            return hashed, session_id
        if why := worker_identity.refusal(registered):
            message = f"--worker-workflow needs the registered worker: {why}"
            raise Invalid(message)
        return worker_identity.name(workflow), session_id
    return _pane_name(pane) or hashed, session_id


def _pane_name(pane: str) -> str | None:
    try:
        result = process.run(
            ["tmux", "display-message", "-p", "-t", pane, "#{pane_title}"],
            timeout=TMUX_TIMEOUT_SECONDS,
        )
    except OSError:
        return None
    if not result.ok:
        return None
    return rules.session_name(result.stdout.decode(errors="replace"))
