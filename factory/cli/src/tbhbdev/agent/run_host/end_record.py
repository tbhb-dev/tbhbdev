"""Name the fault type, role and commit contract on a run's end record."""

from typing import TYPE_CHECKING

from tbhbdev.agent.run_host import publication
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run

EVENT_NAME = "tbhb.run.end"
_TERMINATED = frozenset({124, 143})
_PUBLICATION = frozenset(
    {
        publication.NO_COMMIT,
        publication.NO_PUSH,
        publication.NO_REVIEW,
        publication.NO_PR,
        publication.NO_PUSH_MOVED,
    }
)
_FAULTS = {
    publication.NO_REVIEW: "review.verdict_missing",
    publication.NO_PR: "author.pr_not_opened",
    143: "run.terminated",
}


def _fault_type(rc: int, *, expects_commit: bool) -> str | None:
    """The fault an exit code means, or None when the run did not fault.

    Exit code 6 is a fault only for a run that was required to commit.
    """
    if rc == publication.NO_COMMIT:
        return "run.no_commit" if expects_commit else None
    return _FAULTS.get(rc)


def _rc_class(rc: int) -> str:
    if rc == 0:
        return "ok"
    if rc in _TERMINATED:
        return "terminated"
    return "publication" if rc in _PUBLICATION else "failed"


def attributes(run: Run, entry: JSON) -> dict[str, str | bool | float]:
    """The attributes of RUN's end record, from its own request and ENTRY.

    A run with no role of its own is named for its profile, which is a role.
    The fault type is left out when the run did not fault.
    """
    rc, ended = int(str(entry["exit_code"])), float(str(entry["ended"]))
    expects_commit = run.request.expect_commit
    found: dict[str, str | bool | float] = {
        "event.name": EVENT_NAME,
        "tbhb.run.role": run.request.role or str(run.request.profile),
        "tbhb.run.expects_commit": expects_commit,
        "tbhb.run.rc_class": _rc_class(rc),
        "tbhb.run.duration": ended - run.started,
        "tbhb.archive.key": f"{run.host.name}/{run.files.name}",
    }
    fault = _fault_type(rc, expects_commit=expects_commit)
    if fault is not None:
        found["tbhb.fault.type"] = fault
    return found
