"""Wait for, check, and stop remote runs."""

import json
import time
from contextlib import suppress
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from tbhbdev.agent import metadata, process_group, runfiles, transport
from tbhbdev.agent.decisions import run_state
from tbhbdev.agent.decisions.remote import remote_run
from tbhbdev.agent.decisions.runfiles_names import END_FIELD_BYTES, END_FIELDS
from tbhbdev.agent.driver.decisions import lifecycle as rules
from tbhbdev.agent.driver.decisions import output
from tbhbdev.agent.driver.decisions.lifecycle import LOST_EXIT_CODE, answer_state, state
from tbhbdev.agent.launch.decisions.metadata import Outcome, receipt_from_host
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import polling, ssh

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.agent.launch.decisions.metadata import Run, TerminalReceipt
    from tbhbdev.agent.model import Settings


def _read_field(files: runfiles.RunFiles, field: str) -> str | None:
    with suppress(FileNotFoundError):
        path = files.path(field)
        return runfiles.read_owned(path, END_FIELD_BYTES, field).strip() or None
    return None


def _phase(files: runfiles.RunFiles) -> str | None:
    with suppress(FileNotFoundError):
        return runfiles.read_owned(files.path("phase"), 64, "run phase").strip()
    return None


def _print_json(name: str, phase: str, rc: str, fields: dict[str, str | None]) -> None:
    print(json.dumps({"run": name, "phase": phase, "exit_code": rc, **fields}))


def status_local(files: runfiles.RunFiles, *, as_json: bool = False) -> int:
    rc = "unknown"
    with suppress(FileNotFoundError):
        rc = str(int(runfiles.read_owned(files.exit_code_path(), 64, "return code")))
    trash = (files.root / "trash").glob(f"????????T????????????Z-{files.name}")
    phase = _phase(files)
    if files.path("keep").is_file():
        phase = "kept"
    elif phase is None and rc != "unknown":
        phase = "ended"
    elif phase is None and files.path("request.json").is_file():
        phase = "launching"
    elif phase is None and any(trash):
        phase = "cleaned"
    elif phase is None:
        message = f"{files.name}: unknown run; local record absent"
        raise Invalid(message)
    if as_json:
        written = {field: _read_field(files, field) for field in END_FIELDS}
        _print_json(files.name, phase, rc, written)
        return 0
    print(f"{files.name}: phase={phase} exit_code={rc} (local record absent)")
    return 0


def _kill_recorded(files: runfiles.RunFiles, *, unlocked: bool) -> int | None:
    if run_state.setup_record(_phase(files), launched=files.path("launched").exists()):
        return None
    with suppress(FileNotFoundError):
        recorded = process_group.read_record(files)
        try:
            return process_group.kill_recorded(files, recorded)
        except process_group.StaleGroupError:
            if unlocked:
                raise
    return None


def _report_sent(name: str) -> None:
    print(f"{name}: the review may already be posted, look at the pull request")


def kill_local(files: runfiles.RunFiles, wait_seconds: int) -> int:
    results: list[int] = []

    def killed() -> bool:
        with runfiles.try_lock(files.path("run.lock")) as unlocked:
            if files.exit_code_path().is_file():
                print("already finished")
                results.append(0)
                return True
            if not unlocked and not files.path("stop").exists(follow_symlinks=False):
                files.write("stop", "\n")
            if (rc := _kill_recorded(files, unlocked=unlocked)) is not None:
                results.append(rc)
                return True
            if unlocked:
                message = f"{files.name}: no process group recorded, lock not held"
                raise Invalid(message)
        return False

    deadline = time.monotonic() + wait_seconds
    try:
        if not polling.until(killed, deadline=deadline, interval=0.1):
            message = f"{files.name}: timed out waiting for a process group"
            raise Invalid(message)
    finally:
        # Look only after writing `stop`: `review_post.send` does the reverse.
        if files.path("review.sent").exists(follow_symlinks=False):
            _report_sent(files.name)
    return results[0]


def _report_finished(run: Run, reading: transport.Reading) -> None:
    rc = answer_state(reading.exit_code)
    print(
        f"{run.name}: exit_code={rc}"
        f"{output.sandbox(run.request.authorized_by)}\n{reading.text}",
        end="",
    )
    print("\n" + output.INSPECTION_WARNING)
    if run.request.profile is not Profile.SCRATCH:
        print(output.worktree_kept(run.name, run.host.name, run.request.repo))


def wait(
    settings: Settings,
    run: Run,
    *,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    monotonic = monotonic or time.monotonic
    sleep = sleep or time.sleep
    unreachable = 240
    failed_since = None
    while True:
        attempt = monotonic()
        timeout = (
            unreachable
            if failed_since is None
            else unreachable - (attempt - failed_since)
        )
        try:
            reading = transport.read(
                settings,
                run.host,
                (run.name, run.owner),
                answer=True,
                timeout=min(30, timeout),
            )
        except ssh.TransportError:
            now = monotonic()
            if failed_since is None:
                failed_since = attempt
            result = rules.wait(
                None,
                session=True,
                failed_seconds=now - failed_since,
                unreachable=unreachable,
            )
            if result is not None:
                print(
                    f"{run.name}: exit_code=unreachable"
                    + output.sandbox(run.request.authorized_by)
                )
                print(output.INSPECTION_WARNING)
                return result
        else:
            failed_since = None
            result = rules.wait(
                reading.exit_code,
                session=reading.session,
                failed_seconds=0,
                unreachable=unreachable,
            )
            if result is not None:
                _report_finished(run, reading)
                return result
        sleep(30)


def process_lost(settings: Settings, run: Run, reading: transport.Reading) -> bool:
    """Whether the host lost RUN's process, leaving stub files and an idle log.

    Raises:
        ssh.TransportError: The log probe could not reach the host.
    """
    age = (datetime.now(UTC) - datetime.fromisoformat(run.started)).total_seconds()
    return rules.lost(
        reading.exit_code,
        phase=reading.phase,
        session=reading.session,
        age=age,
        deadline=settings.launch_wait_seconds,
    ) and transport.log_idle(settings, run.host, (run.name, run.owner))


def _starting(*_args: object, **_kwargs: object) -> transport.Reading:
    """The reading of a pending run, without asking its host."""
    text = "\n" * len(END_FIELDS)
    return transport.Reading("starting", None, launched=False, session=False, text=text)


def status(settings: Settings, run: Run, *, as_json: bool = False) -> int:
    read = _starting if metadata.pending(run) else transport.read
    try:
        reading = read(
            settings,
            run.host,
            (run.name, run.owner),
            reason=not as_json,
            end_fields=as_json,
        )
        dead = process_lost(settings, run, reading)
    except ssh.TransportError:
        if as_json:
            _print_json(run.name, "unknown", "unknown", dict.fromkeys(END_FIELDS))
            return 1
        # The host can't answer, so the run may still be live. Print the
        # local record and say the state is unknown instead of failing bare.
        print(
            output.status(
                run.name,
                phase="unknown",
                exit_code="unknown",
                target=(
                    run.host.name,
                    run.host.account,
                    run.request.authorized_by,
                    run.launched_by[0],
                ),
                started=run.started,
            )
            + " host unreachable, run state unknown"
        )
        return 1
    rc = state(reading.exit_code, session=reading.session)
    if dead:
        rc = str(LOST_EXIT_CODE)
    if as_json:
        phase = "dead" if dead else reading.phase
        _print_json(run.name, phase, rc, transport.end_fields(reading))
        return 0
    if not dead and reading.exit_code and reading.text:
        rc += f" ({reading.text.rstrip()})"
    print(
        output.status(
            run.name,
            phase="dead" if dead else reading.phase,
            exit_code=rc,
            target=(
                run.host.name,
                run.host.account,
                run.request.authorized_by,
                run.launched_by[0],
            ),
            started=run.started,
        )
    )
    return 0


def close_session(settings: Settings, run: Run) -> None:
    transport.shell(
        settings,
        run.host,
        remote_run.session(run.name, "kill-session", settings.sockets_dir),
        transport.Stdin(run.owner),
    )


def _retry_stop_call[Result](run: Run, call: Callable[[], Result]) -> Result:
    with suppress(ssh.TransportError):
        return call()
    try:
        return call()
    except ssh.TransportError as exc:
        message = (
            f"{run.name}: could not reach host {run.host.name}. Stop not confirmed."
        )
        raise Invalid(message) from exc


def kill(settings: Settings, run: Run) -> int:
    _retry_stop_call(
        run,
        lambda: transport.shell(
            settings,
            run.host,
            remote_run.stop(run.name, settings.sockets_dir),
            transport.Stdin(run.owner),
        ),
    )
    deadline = time.monotonic() + settings.kill_grace_seconds + 2
    readings: list[transport.Reading] = []

    def finished() -> bool:
        readings.append(
            _retry_stop_call(
                run,
                lambda: transport.read(
                    settings,
                    run.host,
                    (run.name, run.owner),
                    sent=True,
                    timeout=min(30, max(1, deadline - time.monotonic())),
                ),
            )
        )
        reading = readings[-1]
        expired = time.monotonic() >= deadline
        return (
            rules.kill(reading.exit_code, session=reading.session, expired=expired)
            != "poll"
        )

    polling.until(finished, deadline=deadline, interval=0.5)
    reading = readings[-1]
    sent, _, launch = reading.text.partition("\n")
    if sent:
        _report_sent(run.name)
    if run.host.afakt is not None:
        print(launch, end="")
    action = rules.kill(reading.exit_code, session=reading.session, expired=True)
    if action == "write":
        transport.shell(
            settings,
            run.host,
            remote_run.fallback(run.name, settings.sockets_dir),
            transport.Stdin(run.owner),
        )
    elif action == "refuse":
        message = f"{run.name}: session still exists; return code left to run-host"
        raise Invalid(message)
    return 0


def _print_receipt(
    run: Run, outcome: str, receipt: TerminalReceipt | None = None
) -> None:
    elapsed = None if receipt is None else run.elapsed
    end = None if receipt is None else receipt.ended_at
    print(
        json.dumps(
            {
                "run_id": run.run_id,
                "run": run.name,
                "started_at": run.started,
                "ended_at": None if end is None else end.isoformat(),
                "outcome": outcome,
                "cause": None if receipt is None else receipt.cause,
                "exit_code": None if receipt is None else receipt.exit_code,
                "elapsed_seconds": None if elapsed is None else elapsed.total_seconds(),
            }
        )
    )


def collect(settings: Settings, run: Run) -> int:
    if run.run_id is None:
        msg = f"{run.name}: run record has no run_id"
        raise Invalid(msg)
    if run.receipt is not None and run.receipt.outcome is not Outcome.UNKNOWN:
        _print_receipt(run, run.receipt.outcome.value, run.receipt)
        return 0
    try:
        r = transport.read(settings, run.host, (run.name, run.owner), terminal=True)
    except ssh.TransportError:
        _print_receipt(run, Outcome.UNKNOWN.value)
        return 1
    got = receipt_from_host(
        run.run_id, r.text, exit_code=r.exit_code, session=r.session
    )
    if got is None:
        _print_receipt(run, "running")
        return 1
    run.receipt = metadata.append_receipt(got)
    _print_receipt(run, run.terminal_outcome.value, run.receipt)
    return 0
