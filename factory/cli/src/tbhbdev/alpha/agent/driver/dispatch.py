"""Route a coordinator command to the recorded owner and target."""

import sys
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev import telemetry
from tbhbdev.alpha.agent import runfiles, transport
from tbhbdev.alpha.agent.driver import lifecycle as life
from tbhbdev.alpha.agent.driver import metadata, version_heal
from tbhbdev.alpha.agent.driver.cleanup import clean, clean_archived, keep
from tbhbdev.alpha.agent.driver.inspection import export_patch, inspect
from tbhbdev.alpha.agent.driver.launch import execute
from tbhbdev.alpha.agent.driver.metadata import not_owner
from tbhbdev.alpha.agent.driver.steering import send
from tbhbdev.alpha.agent.model import Invalid
from tbhbdev.alpha.agent.run_host.publication import REVIEW_RESERVE, SLOT_FULL

if TYPE_CHECKING:
    import argparse

    from tbhbdev.alpha.agent.model import Settings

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


def dispatch(settings: Settings, args: argparse.Namespace) -> int:
    version_heal.reset()
    if args.verb == "heal":
        return version_heal.heal_hosts(settings, args.hosts)
    if args.verb == "exec":
        stopped = refuse_while_stopped()
        if stopped is not None:
            return stopped
        result = execute(settings, args)
        outcomes = {
            0: {"tbhb.agent.outcome": "ok"},
            SLOT_FULL: {
                "tbhb.agent.outcome": "refused",
                "tbhb.agent.reason": "slot-full",
            },
            REVIEW_RESERVE: {
                "tbhb.agent.outcome": "refused",
                "tbhb.agent.reason": "reserve",
            },
        }
        telemetry.attributes(**outcomes.get(result, {"tbhb.agent.outcome": "failed"}))
        return result
    try:
        run = metadata.load(settings, args.name)
    except FileNotFoundError as missing:
        return dispatch_without_record(settings, args, missing)
    verbs = {"wait": life.wait, "status": life.status, "kill": life.kill, "keep": keep}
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
        case "kill" | "status":
            files = runfiles.RunFiles(metadata.directory(), args.name)
            if args.verb == "kill":
                return life.kill_local(files, settings.launch_wait_seconds)
            return life.status_local(files)
        case "send":
            message = f"{args.name}: unknown run"
            raise Invalid(message) from None
        case _:
            raise missing
