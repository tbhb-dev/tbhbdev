"""The recorded run and its serialized representation."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import StrEnum
from typing import TYPE_CHECKING

from tbhbdev.agent.decisions import request
from tbhbdev.agent.decisions.limits import AdmissionReading
from tbhbdev.agent.launch.decisions.hosts import recorded_host
from tbhbdev.agent.model import NAME, Invalid
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from tbhbdev.agent.model import Host, RunRequest, Settings


class Outcome(StrEnum):
    SUCCESS = "success"
    FAILURE = "failure"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class TerminalReceipt:
    run_id: str
    ended_at: datetime | None
    outcome: Outcome
    cause: str | None = None
    exit_code: int | None = None


class Run:
    """The recorded target and request, with no settings or credential references."""

    def __init__(
        self,
        name: str,
        host: Host,
        run: RunRequest,
        started: str | tuple[str, str | None],
        owner: str,
    ) -> None:
        self.name = name
        self.host = host
        self.request = run
        self._started, self._run_id = (
            started if isinstance(started, tuple) else (started, None)
        )
        self.owner = owner
        # Set while only the launch itself knows whether the run will start.
        self.pending_until: datetime | None = None
        # Records from before run IDs have neither.
        self.run_slug: str | None = None
        self.launched_by: tuple[str | None, str | None] = (None, None)
        self.ignore_limits = False
        self.cli_commit: str | None = None
        self.cli_sha256: str | None = None
        self.admission: AdmissionReading | None = None
        self.ended: tuple[datetime, int] | None = None
        self.receipt: TerminalReceipt | None = None
        self.launch_profile: str | None = None
        self.overrides: tuple[str, ...] = ()

    @property
    def started(self) -> str:
        return self._started

    @property
    def run_id(self) -> str | None:
        return self._run_id

    @property
    def terminal_outcome(self) -> Outcome:
        if self.receipt is not None:
            return self.receipt.outcome
        if self.ended is not None:
            return Outcome.SUCCESS if self.ended[1] == 0 else Outcome.FAILURE
        return Outcome.UNKNOWN

    @property
    def elapsed(self) -> timedelta | None:
        r, e = self.receipt, self.ended
        end = r.ended_at if r is not None else (e[0] if e is not None else None)
        if end is None:
            return None
        start = datetime.fromisoformat(self._started).astimezone(UTC)
        return end.astimezone(UTC) - start


def check_name(name: str) -> None:
    if not NAME.fullmatch(name):
        message = f"run name {name!r} must match {NAME.pattern}"
        raise Invalid(message)


def record_fields(run: Run) -> JSON:
    fields: JSON = {
        **request.to_dict(run.request),
        "run_id": run.run_id,
        "run_name": run.name,
        "run_slug": run.run_slug,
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
    if run.pending_until is not None:
        fields["pending_until"] = run.pending_until.isoformat()
    if run.ended is not None:
        ended_at, exit_code = run.ended
        fields["ended_at"] = ended_at.astimezone(UTC).isoformat()
        fields["exit_code"] = exit_code
    if run.launch_profile is not None:
        fields["launch_profile"] = run.launch_profile
    if run.overrides:
        fields["overrides"] = list(run.overrides)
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
    data: JSON = value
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
    record: JSON = json.loads(text)
    host = recorded_host(settings, str(record.pop("host")), str(record["account"]))
    started = str(record.pop("started"))
    owner = str(record.pop("owner"))
    record.pop("cleaning")
    run_id = _maybe_text(record.pop("run_id", None))
    run_slug = _maybe_text(record.pop("run_slug", None))
    record.pop("run_name", None)
    launched_by = (
        _maybe_text(record.pop("launcher", None)),
        _maybe_text(record.pop("launcher_session", None)),
    )
    # Records from before the limits check have no such field.
    ignore_limits = record.pop("ignore_limits", False)
    cli_commit = _maybe_text(record.pop("cli_commit", None))
    cli_sha256 = _maybe_text(record.pop("cli_sha256", None))
    admission = _maybe_admission(record.pop("admission", None))
    pending_until = record.pop("pending_until", None)
    # A run still going has neither end field.
    ended_at = record.pop("ended_at", None)
    exit_code = record.pop("exit_code", None)
    launch_profile = _maybe_text(record.pop("launch_profile", None))
    raw_overrides = record.pop("overrides", None)
    items: list[object] = raw_overrides if isinstance(raw_overrides, list) else []
    overrides = tuple(str(item) for item in items)
    run = request.parse(record)
    result = Run(name, host, run, (started, run_id), owner)
    if pending_until is not None:
        result.pending_until = datetime.fromisoformat(str(pending_until))
    result.run_slug = run_slug
    result.launched_by = launched_by
    result.ignore_limits = bool(ignore_limits)
    result.cli_commit = cli_commit
    result.cli_sha256 = cli_sha256
    result.admission = admission
    result.launch_profile = launch_profile
    result.overrides = overrides
    if ended_at is not None:
        result.ended = (datetime.fromisoformat(str(ended_at)), _whole(exit_code))
    return result


def receipt_fields(r: TerminalReceipt) -> JSON:
    end = (
        None
        if r.outcome is Outcome.UNKNOWN or r.ended_at is None
        else r.ended_at.astimezone(UTC).isoformat()
    )
    return {
        "run_id": r.run_id,
        "ended_at": end,
        "outcome": r.outcome.value,
        "cause": r.cause,
        "exit_code": r.exit_code,
    }


def receipt_from_dict(data: JSON) -> TerminalReceipt:
    raw_id = data.get("run_id")
    if not isinstance(raw_id, str) or not raw_id.strip():
        msg = "terminal receipt requires run_id"
        raise ValueError(msg)
    outcome = Outcome(str(data["outcome"]))
    raw_end, raw_code = data.get("ended_at"), data.get("exit_code")
    end = (
        None
        if outcome is Outcome.UNKNOWN or raw_end is None
        else datetime.fromisoformat(str(raw_end))
    )
    if end is not None:
        if end.tzinfo is None:
            msg = "terminal receipt requires timezone-aware ended_at"
            raise ValueError(msg)
        end = end.astimezone(UTC)
    cause = _maybe_text(data.get("cause"))
    code = None if raw_code is None else _whole(raw_code)
    if outcome is not Outcome.UNKNOWN and (end is None or not (cause or "").strip()):
        msg = "terminal receipt requires ended_at and cause"
        raise ValueError(msg)
    return TerminalReceipt(raw_id, end, outcome, cause, code)


def upgrades_receipt(current: TerminalReceipt, candidate: TerminalReceipt) -> bool:
    """Whether CANDIDATE replaces CURRENT in receipt reduction and storage."""
    if current.outcome is not Outcome.UNKNOWN:
        return False
    return candidate.outcome is not Outcome.UNKNOWN or (
        current.exit_code is None and candidate.exit_code is not None
    )


def reduce_receipts(text: str) -> dict[str, TerminalReceipt]:
    found: dict[str, TerminalReceipt] = {}
    for line in text.splitlines():
        if not line.strip():
            continue
        r = receipt_from_dict(json.loads(line))
        cur = found.get(r.run_id)
        if cur is None or upgrades_receipt(cur, r):
            found[r.run_id] = r
    return found


def receipt_from_host(
    run_id: str, raw_text: str, *, exit_code: int | None, session: bool
) -> TerminalReceipt | None:
    if text := raw_text.strip():
        try:
            data = json.loads(text)
            if isinstance(data, dict):
                return receipt_from_dict(data | {"run_id": run_id})
        except ValueError, KeyError, TypeError:
            pass
    elif exit_code is None and session:
        return None
    return TerminalReceipt(run_id, None, Outcome.UNKNOWN, "lost", exit_code)
