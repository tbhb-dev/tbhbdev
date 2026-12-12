"""Launch a bundled agent run in process or from the command line."""

import argparse
import json
import sys
import time
from dataclasses import dataclass, replace
from importlib import metadata as pkg
from typing import TYPE_CHECKING, Literal

from tbhbdev import secrets, telemetry, userconfig
from tbhbdev.agent import (
    admission,
    cli_bundle,
    design_context,
    metadata,
    settings,
    transport,
)
from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver import dispatch, hosts, reviews, startup
from tbhbdev.agent.driver import inputs as brief_inputs
from tbhbdev.agent.driver import launch as driver_launch
from tbhbdev.agent.launch import ship, usage
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.launch.decisions import launch as plan
from tbhbdev.agent.launch.decisions.launch import LaunchOptions
from tbhbdev.agent.model import OS, Invalid, Profile, Settings
from tbhbdev.agent.run_host.publication import REVIEW_RESERVE, SLOT_FULL
from tbhbdev.config import agent as config
from tbhbdev.config import host_names
from tbhbdev.identity import worker_identity
from tbhbdev.scan_config import source
from tbhbdev.support import arguments, host_tools, ssh

if TYPE_CHECKING:
    from tbhbdev.agent.launch.decisions.metadata import Run

_OPTIONAL = ("--ref", "--start-ref", "--reason", "--claude-profile")
_EXTRA = ("--unsandboxed", "--schema", "--variant", "--role", "--job-kind")
_REFUSED_EXITS = {SLOT_FULL: "slot-full", REVIEW_RESERVE: "reserve"}
_NO_HOST = 3

type LaunchOutcome = Literal["started", "adopted", "wait", "refused", "failed"]


@dataclass(frozen=True)
class LaunchResult:
    outcome: LaunchOutcome
    exit_code: int
    run: Run | None = None
    error: Exception | None = None


def duration(text: str) -> int:
    value = config.parse_duration(text)
    if value is None:
        message = "must be bare seconds or a number ending in s, m or h, up to 7 days"
        raise argparse.ArgumentTypeError(message)
    return value


def build_parser(prog: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=prog)
    target = p.add_mutually_exclusive_group()
    target.add_argument("--host", help="launch on this host (default: pick one)")
    target.add_argument("--os", type=OS, choices=list(OS), default=OS.LINUX)
    for flag in ("--model", "--effort"):
        p.add_argument(flag, required=True)
    for flag in ("--repo", *_OPTIONAL, *_EXTRA):
        p.add_argument(flag)
    for flag in ("--allow-non-gemini", "--ignore-limits", "--steer"):
        p.add_argument(flag, action="store_true")
    p.add_argument("--profile", choices=("build", "review", "scratch"), required=True)
    p.add_argument("--harness", choices=("codex", "claude", "agy"))
    p.add_argument("--fetch-ref", action="append", default=[])
    p.add_argument("--attr", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--expect-commit", action=argparse.BooleanOptionalAction)
    p.add_argument("--account")
    p.add_argument("--timeout", type=duration)
    p.add_argument("--class", dest="class_")
    p.add_argument("--worker-workflow", type=worker_identity.workflow)
    p.add_argument("name")
    p.add_argument("prompt_file")
    return p


def _refuse_host_names(args: LaunchOptions, loaded: Settings) -> None:
    known = settings.known_host_names(loaded)
    if host_names.contains_host_name(args.name, known):
        message = "run name contains a host name"
        raise ValueError(message)
    if args.start_ref and host_names.contains_host_name(args.start_ref, known):
        message = "start ref contains a host name"
        raise ValueError(message)


def _scan_config(profile: Profile) -> source.ScanConfig:
    reference = userconfig.optional_string("scan", "config")
    if reference is None:
        if profile is Profile.BUILD:
            message = "For builds, configure [scan] config with a private reference."
            raise ValueError(message)
        print(
            "warning: no [scan] config is set; scanning with the public scan config",
            file=sys.stderr,
        )
        scan = source.public()
    else:
        scan = source.load(
            reference, lambda ref: secrets.read(ref, resolve=host_tools.resolve)
        )
    telemetry.attributes(
        **{
            "tbhb.scan_config.sha256": scan.sha256,
            "tbhb.scan_config.rules": str(scan.rules),
        }
    )
    return scan


def _admit(loaded: Settings, args: LaunchOptions, run: Run, deadline: float) -> None:
    host, run.admission = hosts.admit_launch_host(loaded, args, run, deadline)
    if host is not run.host:
        # A host filled during the review lookup; the resolved commit stays.
        run.host = host
        run.request = replace(
            run.request,
            account=host.account,
            max_concurrent_runs=host.max_concurrent_runs,
        )
        usage.check_launch_usage(run.request)
        driver_launch.launch_attributes(run)


def _execute(loaded: Settings, args: LaunchOptions) -> LaunchResult:
    attrs = reviews.with_brief_name(list(args.attr), args.profile, args.prompt_file)
    chosen = None
    if args.host is None:
        wait = time.monotonic() + loaded.launch_wait_seconds
        chosen, _ = hosts.launch_host(loaded, args, None, wait, heal=False)
    run = driver_launch.prepare(loaded, args, host=chosen)
    run.request = plan.with_attributes(run.request, attrs)
    driver_launch.launch_attributes(run)
    review = run.request.profile is Profile.REVIEW
    if review and args.ref is not None:
        # The run host's account can't read a private repository; this one can.
        listed = plan.COMMIT.fullmatch(args.ref) is None
        refs = driver_launch.listing(run.request.repo, args.ref) if listed else ""
        run.request = replace(run.request, commit=plan.resolve_ref(args.ref, refs))
    prompt_text = brief_inputs.checked_prompt(args)
    schema_text = brief_inputs.checked_schema(args)
    designs = (
        design_context.collect(prompt_text)
        if run.request.profile in (Profile.BUILD, Profile.REVIEW)
        else None
    )
    scan = _scan_config(run.request.profile)
    bundle, run.cli_commit, run.cli_sha256 = cli_bundle.installed()
    deadline = time.monotonic() + loaded.launch_wait_seconds
    # The launch ships its own bundle, so the host is judged but never healed.
    _admit(loaded, args, run, deadline)
    telemetry.attributes(**hosts.reading_attributes(run.admission))
    with metadata.launch_lock():
        if (existing := metadata.lookup(loaded, run.name)) is not None:
            return LaunchResult("adopted", 0, existing)
        if review:
            reviews.refuse_live_duplicate(loaded, run)
        reviews.refuse_live_duplicate_build(loaded, run)
        metadata.save(run)
    body = json.dumps(request.to_dict(run.request))
    inputs = transport.Inputs(
        body, prompt_text, schema_text, run.owner, designs=designs
    )
    try:
        shipping = time.monotonic()
        ship.send(loaded, run.host, run, bundle, inputs, deadline - shipping, scan.text)
        owner = transport.Stdin(run.owner, f"{time.monotonic() - shipping}\n".encode())
        cmd = bootstrap.start(
            run.name,
            loaded.sockets_dir,
            run.host.name,
            (run.cli_sha256, scan.sha256),
            steer=args.steer,
        )
        transport.call(
            loaded, run.host, cmd, owner, timeout=deadline - time.monotonic()
        )
    except transport.CollisionError:
        metadata.archive_metadata(metadata.metadata_path(run.name), run.started)
        raise
    except ssh.TransportError as exc:
        return LaunchResult("failed", startup.start_error(loaded, run, exc), run)
    try:
        code = startup.poll_launch(loaded, run, deadline)
    except transport.CollisionError:
        metadata.not_owner(run)
    except ssh.TransportError:
        code = startup.unconfirmed(loaded, run, "unreachable")
    if code == 0:
        return LaunchResult("started", code, run)
    outcome = "wait" if code in _REFUSED_EXITS else "failed"
    return LaunchResult(outcome, code, run)


def launch(options: LaunchOptions) -> LaunchResult:
    """Start a run or adopt the coordinator record already using its key."""
    try:
        if dispatch.refuse_while_stopped() is not None:
            return LaunchResult("refused", 1)
        loaded = settings.load()
        _refuse_host_names(options, loaded)
        existing = metadata.lookup(loaded, options.name)
        if existing is not None:
            return LaunchResult("adopted", 0, existing)
        plan.check_steer(options)
        plan.check_repo(options)
        if options.profile == "review" and not options.ref:
            options = replace(options, ref="HEAD")
        result = _execute(loaded, options)
    except hosts.NoHostError as exc:
        return LaunchResult("wait", _NO_HOST, error=exc)
    except ValueError as exc:
        retry = isinstance(exc, admission.SlotFullError) or (
            isinstance(exc, hosts.RefusalError)
            and exc.reason in {"load", "memory", "pressure"}
        )
        return LaunchResult("wait" if retry else "refused", 1, error=exc)
    except (userconfig.ConfigError, OSError, pkg.PackageNotFoundError) as exc:
        return LaunchResult("failed", 1, error=exc)
    if reason := _REFUSED_EXITS.get(result.exit_code):
        telemetry.attributes(
            **{
                "tbhb.agent.outcome": "refused",
                "tbhb.agent.reason": reason,
            }
        )
    elif result.outcome != "adopted":
        telemetry.attributes(
            **{"tbhb.agent.outcome": "ok" if result.exit_code == 0 else "failed"}
        )
    return result


def main(argv: list[str], prog: str) -> int:
    args = arguments.parse(build_parser(prog), argv)
    if isinstance(args, int):
        return args
    args.attr = tuple(args.attr)
    args.fetch_ref = tuple(args.fetch_ref)
    result = launch(LaunchOptions(**vars(args)))
    if result.outcome == "adopted":
        message = (
            "run metadata already exists. "
            f"Run `tbhbdev agent clean --force {args.name}`"
        )
        raise Invalid(message)
    if result.exit_code == _NO_HOST and result.error is not None:
        print(f"{prog}: {result.error}", file=sys.stderr)
    elif result.error is not None:
        raise Invalid(str(result.error)) from result.error
    return result.exit_code
