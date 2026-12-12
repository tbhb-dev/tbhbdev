"""Route a coordinator command to the recorded owner and target."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import telemetry
from tbhbdev.agent import lifecycle as life
from tbhbdev.agent import metadata, runfiles, runs, transport
from tbhbdev.agent.cleanup import clean, clean_archived, keep
from tbhbdev.agent.driver import version_heal
from tbhbdev.agent.driver.inspection import export_patch, inspect
from tbhbdev.agent.driver.steering import send
from tbhbdev.agent.metadata import not_owner
from tbhbdev.agent.model import Invalid

if TYPE_CHECKING:
    import argparse

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Settings

# One fixed path, so no config can hide the stop.
SWITCH = Path("/var/lib/tbhbdev/factory.stopped")


def refuse_while_stopped() -> int | None:
    """Return 1 and mark the span refused while the operator stop switch exists.

    The switch is the fixed `SWITCH` path, checked on every call whatever the
    user config says, so removing it lets the next launch start. Only a missing
    file means not stopped. A switch that can't be read refuses the launch.
    """
    try:
        SWITCH.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        detail = (
            f"the factory stop switch {SWITCH} can't be read ({exc.strerror}), "
            "so the factory counts as stopped"
        )
    else:
        detail = f"the factory is stopped: remove {SWITCH} to start runs again"
    telemetry.attributes(
        **{"tbhb.agent.outcome": "refused", "tbhb.agent.reason": "factory-stopped"}
    )
    print(detail, file=sys.stderr)
    return 1


def _kill(_settings: Settings, run: Run) -> int:
    return _stop(run.name)


def _stop(name: str) -> int:
    """Stop the run NAME and return the exit status its answer maps to."""
    answer = runs.stop(name)
    if isinstance(answer, runs.Stopped):
        return 0
    if answer.code is None:
        raise Invalid(answer.reason)
    return answer.code


def dispatch(settings: Settings, args: argparse.Namespace) -> int:
    version_heal.reset()
    if args.verb == "heal":
        return version_heal.heal_hosts(settings, args.hosts)
    try:
        run = metadata.load(settings, args.name)
    except FileNotFoundError as missing:
        return dispatch_without_record(settings, args, missing)
    verbs = {
        "wait": life.wait,
        "keep": keep,
        "kill": _kill,
    }
    try:
        if args.verb == "diff" and args.patch:
            result = export_patch(run)
        elif args.verb in {"log", "diff"}:
            limit = args.n if args.verb == "log" else None
            result = inspect(settings, run, limit=limit)
        elif args.verb == "clean":
            print(clean(settings, run, force=args.force), end="")
            result = 0
        elif args.verb == "send":
            result = send(settings, run, args.message)
        elif args.verb == "status":
            result = life.status(settings, run, as_json=args.json)
        else:
            result = verbs[args.verb](settings, run)
    except transport.CollisionError:
        not_owner(run)
    else:
        return result


def dispatch_without_record(
    settings: Settings, args: argparse.Namespace, missing: FileNotFoundError
) -> int:
    match args.verb:
        case "clean":
            return clean_archived(settings, args.name, force=args.force)
        case "kill":
            return _stop(args.name)
        case "status":
            files = runfiles.RunFiles(metadata.directory(), args.name)
            return life.status_local(files, as_json=args.json)
        case "send":
            message = f"{args.name}: unknown run"
            raise Invalid(message) from None
        case _:
            raise missing
