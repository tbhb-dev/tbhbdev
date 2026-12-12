"""Observe a remote launch and unwind unconfirmed startup."""

import time
from typing import TYPE_CHECKING, cast

from tenacity import Retrying, retry_if_result, wait_fixed

from tbhbdev.agent import shims, transport
from tbhbdev.agent.cleanup import clean
from tbhbdev.agent.decisions.remote import remote_shell
from tbhbdev.agent.driver.decisions import lifecycle as rules
from tbhbdev.agent.driver.decisions.output import launched, sandbox
from tbhbdev.agent.lifecycle import close_session, kill
from tbhbdev.agent.metadata import not_owner
from tbhbdev.agent.run_host.publication import REVIEW_RESERVE, SLOT_FULL
from tbhbdev.support import ssh

if TYPE_CHECKING:
    from collections.abc import Callable

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings


def recover_transfer(settings: Settings, run: Run) -> None:
    try:
        transport.shell(
            settings, run.host, remote_shell.owned(run.name), transport.Stdin(run.owner)
        )
    except transport.CollisionError:
        not_owner(run)
    except ssh.TransportError:
        # An unreachable host may have started the run. Keep its owner claim
        # so later verbs can reach it once the connection recovers.
        pass


def finish(settings: Settings, run: Run, reading: transport.Reading) -> int:
    # The host may still be closing its pane after committing the rc.
    close_session(settings, run)
    print(
        f"{run.name}: exit_code={reading.exit_code}"
        f"{sandbox(run.request.authorized_by)}"
        f"\n{reading.text}",
        end="",
    )
    if reading.exit_code and not reading.launched:
        # A refusal before the harness starts must release both claims
        # so the name can be used again. Keep the refusal log in trash.
        clean(settings, run, force=True)
    if reading.launched and reading.exit_code in {SLOT_FULL, REVIEW_RESERVE}:
        # The harness can return these codes after acquiring a slot.
        return 1
    return reading.exit_code or 0


def poll_launch(
    settings: Settings,
    run: Run,
    deadline: float,
    *,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> int:
    monotonic = monotonic or time.monotonic
    poll_deadline = deadline

    def probe() -> int | None:
        nonlocal poll_deadline
        reading = transport.read(
            settings,
            run.host,
            (run.name, run.owner),
            timeout=poll_deadline - monotonic(),
        )
        poll_deadline = rules.launch_deadline(
            reading.phase, deadline, shims.SHIM_SECONDS
        )
        action = rules.launch(
            reading.exit_code,
            launched=reading.launched,
            expired=monotonic() >= poll_deadline,
        )
        if action == "finished":
            return finish(settings, run, reading)
        if action == "launched":
            print(
                launched(
                    run.name,
                    run.host.name,
                    run.host.account,
                    authorized_by=run.request.authorized_by,
                )
            )
            return 0
        if action == "deadline":
            return unconfirmed(settings, run, reading.phase)
        return None

    status = Retrying(
        sleep=sleep or time.sleep,
        retry=retry_if_result(lambda status: status is None),
        wait=wait_fixed(0.5),
    )(probe)
    return cast("int", status)


def unconfirmed(settings: Settings, run: Run, phase: str) -> int:
    print(
        f"{run.name}: launch unconfirmed host={run.host.name} phase={phase}"
        + sandbox(run.request.authorized_by)
    )
    try:
        kill(settings, run)
    except transport.CollisionError:
        not_owner(run)
    return 1


def start_error(settings: Settings, run: Run, error: ssh.TransportError) -> int:
    """Report a failed start call: phase=unreachable only when ssh itself failed."""
    recover_transfer(settings, run)
    tail = sandbox(run.request.authorized_by)
    if isinstance(error, transport.RemoteExitError):
        print(
            f"{run.name}: launch failed host={run.host.name} phase=remote-failed{tail}"
            f"\n{error}"
        )
        return 1
    unconfirmed_line = f"{run.name}: launch unconfirmed host={run.host.name}"
    print(f"{unconfirmed_line} phase=unreachable{tail}")
    return 75
