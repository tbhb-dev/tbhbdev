"""Report the next PR-loop step for one pull request."""

import json
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Literal, cast

from tbhbdev import userconfig
from tbhbdev.alpha.agent import runfiles
from tbhbdev.alpha.agent import settings as agent_settings
from tbhbdev.alpha.agent import transport as agent_transport
from tbhbdev.alpha.agent.driver import metadata as agent_metadata
from tbhbdev.alpha.pr_loop_decide import Observed, Recorded, decide
from tbhbdev.alpha.pull_request import github as pr_github
from tbhbdev.alpha.pull_request import tools as pr_tools
from tbhbdev.alpha.pull_request.metadata import NAME_WITH_OWNER
from tbhbdev.alpha.pull_request.tools import GH

if TYPE_CHECKING:
    from collections.abc import Mapping

BAD_ARGUMENTS = 64
_ERROR_LIMIT = 200
_STALL_AFTER = timedelta(minutes=30)
_PR_FIELDS = (
    "state,headRefOid,isDraft,mergeable,reviewDecision,statusCheckRollup,reviews"
)
_STATES: dict[object, Literal["OPEN", "MERGED", "CLOSED"]] = {
    "OPEN": "OPEN",
    "MERGED": "MERGED",
    "CLOSED": "CLOSED",
}
_MERGEABLE: dict[object, Literal["MERGEABLE", "CONFLICTING", "UNKNOWN"]] = {
    "MERGEABLE": "MERGEABLE",
    "CONFLICTING": "CONFLICTING",
    "UNKNOWN": "UNKNOWN",
}
_DECISIONS: dict[object, Literal["APPROVED", "CHANGES_REQUESTED", ""]] = {
    "APPROVED": "APPROVED",
    "CHANGES_REQUESTED": "CHANGES_REQUESTED",
}
_KINDS = {"done": "DONE", "wait": "WAIT", "needs_model": "NEEDS-MODEL"}


def _as_int(value: object) -> int:
    return value if isinstance(value, int) else 0


def _opt_str(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _read_run(name: str) -> tuple[str, int | None, datetime] | None:
    try:
        loaded = agent_settings.load()
        run = agent_metadata.load(loaded, name)
        reading = agent_transport.read(loaded, run.host, (run.name, run.owner))
        started = datetime.fromisoformat(run.started)
    except userconfig.ConfigError, OSError, ValueError:
        return None
    return reading.phase, reading.rc, started


def _run_out(name: str | None) -> bool:
    if name is None:
        return False
    status = _read_run(name)
    return status is not None and status[0] != "ended"


def _review_phase(
    name: str | None,
) -> Literal["running", "stalled", "ended_ok", "ended_badly"] | None:
    if name is None:
        return None
    status = _read_run(name)
    if status is None:
        return "ended_badly"
    phase, rc, started = status
    if phase == "ended":
        return "ended_ok" if rc == 0 else "ended_badly"
    return "running" if datetime.now(UTC) - started <= _STALL_AFTER else "stalled"


def _ci_status(rollup: object) -> tuple[str, str | None] | None:
    entries = cast("list[dict[str, object]]", rollup or [])
    matches = [entry for entry in entries if entry.get("name") == "conclusion"]
    if not matches:
        return None
    last = matches[-1]
    conclusion = last.get("conclusion")
    return (
        str(last.get("status") or ""),
        conclusion if isinstance(conclusion, str) else None,
    )


def _approved_at_head(reviews: object, head: str) -> bool:
    entries = cast("list[dict[str, object]]", reviews or [])
    approved = [
        (str(entry.get("submittedAt") or ""), index, entry)
        for index, entry in enumerate(entries)
        if entry.get("state") == "APPROVED"
    ]
    if not approved:
        return False
    _, _, newest = max(approved)
    commit = newest.get("commit")
    if not isinstance(commit, dict):
        return False
    return cast("dict[str, object]", commit).get("oid") == head


def _observe(pr: Mapping[str, object], state: Mapping[str, object]) -> Observed:
    head = str(pr.get("headRefOid") or "")
    return Observed(
        state=_STATES.get(pr.get("state"), "OPEN"),
        head=head,
        is_draft=bool(pr.get("isDraft")),
        mergeable=_MERGEABLE.get(pr.get("mergeable"), "UNKNOWN"),
        review_decision=_DECISIONS.get(pr.get("reviewDecision"), ""),
        ci=_ci_status(pr.get("statusCheckRollup")),
        approved_at_head=_approved_at_head(pr.get("reviews"), head),
        fix_run_out=_run_out(_opt_str(state.get("fix_run"))),
        merge_main_run_out=_run_out(_opt_str(state.get("mm_run"))),
        review_run=_review_phase(_opt_str(state.get("review_run"))),
    )


def loop(repo: str, number: int) -> int:
    """Print the next PR-loop step for ``repo`` pull request ``number``."""
    if not NAME_WITH_OWNER.fullmatch(repo) or number <= 0:
        print(
            f"tbhbdev alpha pr loop: invalid arguments: {repo!r} {number}",
            file=sys.stderr,
        )
        return BAD_ARGUMENTS
    name = repo.split("/", 1)[1]
    done = pr_tools.run(
        [
            pr_tools.find_tool(GH),
            "pr",
            "view",
            str(number),
            "-R",
            repo,
            "--json",
            _PR_FIELDS,
        ]
    )
    data = pr_github.gh_data(done)
    if not isinstance(data, dict):
        detail = " ".join((done.stderr or done.stdout).split())[:_ERROR_LIMIT]
        print(f"NEEDS-MODEL {name}#{number} gh pr view failed: {detail}")
        return 0
    path = (
        runfiles.state_home(Path.home())
        / "tbhbdev"
        / "pr-loop"
        / f"{name}-{number}.json"
    )
    state: dict[str, object] = json.loads(path.read_text()) if path.is_file() else {}
    recorded = Recorded(
        rounds=_as_int(state.get("rounds")),
        extra_rounds=_as_int(state.get("extra_round")),
        review_head=_opt_str(state.get("review_head")),
        judged_head=_opt_str(state.get("judged_head")),
        held=bool(state.get("hold")),
        rereview=bool(state.get("rereview")),
        merge_main_head=_opt_str(state.get("mm_head")),
    )
    step = decide(_observe(cast("dict[str, object]", data), state), recorded)
    kind = f"ACT:{step.action}" if step.kind == "act" else _KINDS[step.kind]
    print(f"{kind} {name}#{number} {step.reason}")
    return 0
