"""Reading the launching session's name and id from the harness."""

import os

from tbhbdev.agent.launch.decisions import launcher as rules
from tbhbdev.agent.model import Invalid
from tbhbdev.identity import worker_identity
from tbhbdev.support import process

TMUX_TIMEOUT_SECONDS = 5


def session(
    workflow: str | None = None, registered: str | None = None
) -> tuple[str | None, str | None]:
    """The launching session's name from its tmux pane title, and its session id.

    With no tmux pane, WORKFLOW names the registered worker's launch as
    `worker/<WORKFLOW>`. REGISTERED is the `[agent.worker] path`.

    Raises:
        Invalid: WORKFLOW is given with no pane and the caller isn't a
            descendant of the registered worker.
    """
    session_id = os.environ.get("CLAUDE_CODE_SESSION_ID") or None
    pane = os.environ.get("TMUX_PANE")
    if not pane:
        if workflow is None:
            return None, session_id
        if why := worker_identity.refusal(registered):
            message = f"--worker-workflow needs the registered worker: {why}"
            raise Invalid(message)
        return worker_identity.name(workflow), session_id
    try:
        result = process.run(
            ["tmux", "display-message", "-p", "-t", pane, "#{pane_title}"],
            timeout=TMUX_TIMEOUT_SECONDS,
        )
    except OSError:
        return None, session_id
    if not result.ok:
        return None, session_id
    return rules.session_name(result.stdout.decode(errors="replace")), session_id
