"""The recorded run and its serialized representation."""

import json
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tbhbdev.alpha.agent.decisions import request
from tbhbdev.alpha.agent.decisions.limits import AdmissionReading
from tbhbdev.alpha.agent.driver.decisions.hosts import select_host
from tbhbdev.alpha.agent.model import NAME, Invalid

if TYPE_CHECKING:
    from tbhbdev.alpha.agent.model import Host, RunRequest, Settings


class Run:
    """The recorded target and request, with no settings or credential references."""

    def __init__(
        self,
        name: str,
        host: Host,
        run: RunRequest,
        started: str,
        owner: str,
    ) -> None:
        self.name = name
        self.host = host
        self.request = run
        self.started = started
        self.owner = owner
        self.launched_by: tuple[str | None, str | None] = (None, None)
        self.ignore_limits = False
        self.cli_commit: str | None = None
        self.cli_sha256: str | None = None
        self.admission: AdmissionReading | None = None
        self.ended: tuple[datetime, int] | None = None


def check_name(name: str) -> None:
    if not NAME.fullmatch(name):
        message = f"run name {name!r} must match {NAME.pattern}"
        raise Invalid(message)


def record_fields(run: Run) -> dict[str, object]:
    fields: dict[str, object] = {
        **request.to_dict(run.request),
        "host": run.host.name,
        "started": run.started,
        "owner": run.owner,
        "launcher": run.launched_by[0],
        "launcher_session": run.launched_by[1],
        "cleaning": False,  # Older coordinators expect this field.
        "ignore_limits": run.ignore_limits,
        "cli_commit": run.cli_commit,
        "cli_sha256": run.cli_sha256,
        "admission": None if run.admission is None else run.admission.to_dict(),
    }
    if run.ended is not None:
        ended_at, exit_code = run.ended
        fields["ended_at"] = ended_at.astimezone(UTC).isoformat()
        fields["exit_code"] = exit_code
    return fields


def _maybe_text(value: object) -> str | None:
    return value if isinstance(value, str) else None


def _real(value: object) -> float:
    if isinstance(value, int | float) and not isinstance(value, bool):
        return float(value)
    message = "invalid admission reading"
    raise TypeError(message)


def _whole(value: object) -> int:
    if type(value) is int:
        return value
    message = "invalid admission reading"
    raise TypeError(message)


def _maybe_admission(value: object) -> AdmissionReading | None:
    if not isinstance(value, dict):
        return None
    data: dict[str, object] = value
    pressure = data["pressure"]
    return AdmissionReading(
        _real(data["load"]),
        _whole(data["cpus"]),
        _whole(data["memory_available_kib"]),
        None if pressure is None else _real(pressure),
        _whole(data["recent_admitted"]),
        _whole(data["held_slots"]),
    )


def parse_record(settings: Settings, name: str, text: str) -> Run:
    record: dict[str, object] = json.loads(text)
    host = select_host(settings, str(record.pop("host")), str(record["account"]))
    started = str(record.pop("started"))
    owner = str(record.pop("owner"))
    record.pop("cleaning")
    launched_by = (
        _maybe_text(record.pop("launcher", None)),
        _maybe_text(record.pop("launcher_session", None)),
    )
    # Records from before the limits check have no such field.
    ignore_limits = record.pop("ignore_limits", False)
    cli_commit = _maybe_text(record.pop("cli_commit", None))
    cli_sha256 = _maybe_text(record.pop("cli_sha256", None))
    admission = _maybe_admission(record.pop("admission", None))
    # A run still going has neither end field.
    ended_at = record.pop("ended_at", None)
    exit_code = record.pop("exit_code", None)
    run = request.parse(record)
    result = Run(name, host, run, started, owner)
    result.launched_by = launched_by
    result.ignore_limits = bool(ignore_limits)
    result.cli_commit = cli_commit
    result.cli_sha256 = cli_sha256
    result.admission = admission
    if ended_at is not None:
        result.ended = (datetime.fromisoformat(str(ended_at)), _whole(exit_code))
    return result
