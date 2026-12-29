"""Encode the index entry for a run and its outcome."""

from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import request
from tbhbdev.agent.runfiles import INDEX_VERSION

if TYPE_CHECKING:
    from tbhbdev.agent.model import RunRequest
    from tbhbdev.support.json import JSON


@dataclass(frozen=True)
class IndexRun:
    request: RunRequest
    name: str
    host: str
    started: float
    worktree: str | None
    claude_profile: str | None
    trace_id: str | None = None
    afakt: bool = False


def index_entry(run: IndexRun, rc: int | None, *, ended: float | None) -> JSON:
    fields = request.to_dict(run.request)
    extra = {"plan_model": fields["plan_model"]} if "plan_model" in fields else {}
    if run.afakt:
        extra["afakt"] = True
    return (
        {
            key: fields[key]
            for key in (
                "v",
                "kind",
                "harness",
                "model",
                "account",
                "repo",
                "class",
                "variant",
                "profile",
                "effort",
                "reason",
                "role",
                "unsandboxed",
                "authorized_by",
            )
        }
        | extra
        | {
            "index_v": INDEX_VERSION,
            "run": run.name,
            "host": run.host,
            "worktree": run.worktree,
            "started": run.started,
            "ended": ended,
            "exit_code": rc,
            "cleaned": None,
            "kept": False,
            "claude_profile": run.claude_profile,
            "trace_id": run.trace_id,
            "state": "running" if rc is None else "ended",
        }
    )
