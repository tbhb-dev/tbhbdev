"""The driver entry point for a bundled agent launch."""

import argparse
import json
import os
import sys
import time
from contextlib import contextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from importlib import metadata as pkg
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING

from tbhbdev import secrets, telemetry, userconfig
from tbhbdev.agent import (
    cli_bundle,
    design_context,
    metadata,
    settings,
    transport,
)
from tbhbdev.agent.cleanup import clean
from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver import dispatch, hosts, reviews, startup
from tbhbdev.agent.driver import inputs as brief_inputs
from tbhbdev.agent.driver import launch as driver_launch
from tbhbdev.agent.launch import rotation, ship, usage
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.launch.decisions import launch as plan
from tbhbdev.agent.launch.decisions.hosts import select_host
from tbhbdev.agent.model import OS, Invalid, Profile, Settings
from tbhbdev.agent.run_host.publication import REVIEW_RESERVE, SLOT_FULL
from tbhbdev.config import agent as config
from tbhbdev.config import host_names
from tbhbdev.config import model as config_model
from tbhbdev.identity import worker_identity
from tbhbdev.scan_config import source
from tbhbdev.support import arguments, host_tools, ssh
from tbhbdev.support.tools import actions_variable

if TYPE_CHECKING:
    from collections.abc import Generator

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import RunRequest

_OPTIONAL = ("--ref", "--start-ref", "--reason", "--plan-model")
_EXTRA = ("--unsandboxed", "--schema", "--variant", "--role", "--job-kind")
_REFUSED_EXITS = {SLOT_FULL: "slot-full", REVIEW_RESERVE: "reserve"}
_NO_HOST = 3
_EXEMPT = "PR_SIZE_EXEMPT"
_REFUSALS = (userconfig.ConfigError, OSError, ValueError, pkg.PackageNotFoundError)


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
        p.add_argument(flag)
    for flag in ("--repo", *_OPTIONAL, *_EXTRA):
        p.add_argument(flag)
    p.add_argument(
        "--claude-source", dest="claude_profile", help="Claude capacity source"
    )
    p.add_argument(
        "--claude-profile",
        dest="claude_profile",
        deprecated=True,
        help=argparse.SUPPRESS,
    )
    for flag in ("--allow-non-gemini", "--ignore-limits", "--steer"):
        p.add_argument(flag, action="store_true")
    p.add_argument(
        "--profile",
        choices=(*config_model.LAUNCH_PROFILE_NAMES, "review", "scratch"),
        required=True,
    )
    p.add_argument("--harness", choices=("codex", "claude", "agy"))
    p.add_argument(
        "--no-tools", action="store_true", help="disable tools for a scratch run"
    )
    p.add_argument("--fetch-ref", action="append", default=[])
    p.add_argument("--attr", action="append", default=[], metavar="KEY=VALUE")
    p.add_argument("--expect-commit", action=argparse.BooleanOptionalAction)
    p.add_argument("--account", help="OS account for the run")
    p.add_argument("--timeout", type=duration)
    p.add_argument("--class", dest="class_")
    p.add_argument("--worker-workflow", type=worker_identity.workflow)
    p.add_argument("name")
    p.add_argument("prompt_file")
    return p


def _refuse_host_names(args: argparse.Namespace, loaded: Settings) -> None:
    known = settings.known_host_names(loaded)
    if host_names.contains_host_name(args.name, known):
        message = "run name contains a host name"
        raise ValueError(message)
    if args.start_ref and host_names.contains_host_name(args.start_ref, known):
        message = "start ref contains a host name"
        raise ValueError(message)


def _refuse_afakt_host(loaded: Settings, args: argparse.Namespace) -> None:
    # Before prepare_run, which records a provider's turn. The picker never
    # chooses such a host, because its table forbids auto_select.
    if args.host is None:
        return
    host = select_host(loaded, args.host, args.account)
    if host.afakt is not None:
        message = (
            f"host {host.name!r} is for runs in afakt, "
            "so an ordinary run can't start there"
        )
        raise Invalid(message)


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


def _with_size_exempt(request: RunRequest) -> RunRequest:
    """REQUEST with its repository's PR_SIZE_EXEMPT, which a run can't read."""
    if not request.repo:
        return request
    if (inherited := os.environ.get(_EXEMPT)) is not None:
        return replace(request, size_exempt=inherited)
    value, why = actions_variable(request.repo, _EXEMPT)
    # A repository without the variable has nothing to report.
    if why and f"variable {_EXEMPT} was not found" not in why:
        print(f"no exemption from {_EXEMPT}: {why}", file=sys.stderr)
    return replace(request, size_exempt=value or None)


def _admit(
    loaded: Settings, args: argparse.Namespace, run: Run, deadline: float
) -> None:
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


def _resolve_review_commit(run: Run, ref: str) -> None:
    # The run host's account can't read a private repository; this one can.
    listed = plan.COMMIT.fullmatch(ref) is None
    refs = driver_launch.listing(run.request.repo, ref) if listed else ""
    run.request = replace(run.request, commit=plan.resolve_ref(ref, refs))


def _claim(loaded: Settings, run: Run, *, review: bool) -> None:
    """Reserve the name and key of RUN, and give them back if it's a duplicate.

    Of two launches at the same moment, the later one finds the record of the
    earlier one. The lock is free again before any host is asked. The record is
    pending until the host has the files, so that no other command removes it. It
    expires after twice ``launch_wait_seconds``: once to ask the hosts, and once to
    send the files.
    """
    longest = timedelta(seconds=2 * loaded.launch_wait_seconds)
    with metadata.launch_lock():
        others = reviews.recorded_runs(loaded)
        run.pending_until = datetime.now(UTC) + longest
        metadata.save(run)
    try:
        if review:
            reviews.refuse_live_duplicate(loaded, run, others)
        reviews.refuse_live_duplicate_build(loaded, run, others)
    except BaseException:
        metadata.use_own(run, Path.unlink)
        raise


def _confirm(loaded: Settings, run: Run) -> None:
    try:
        metadata.confirm(run)
    except Invalid:
        # Without its record, no other command can clean up the run's files.
        clean(loaded, run, force=True)
        raise


@contextmanager
def _step(steps: dict[str, float], name: str) -> Generator[None]:
    started = perf_counter()
    try:
        yield
    finally:
        steps[name] = perf_counter() - started


def _execute(args: argparse.Namespace) -> int:
    steps: dict[str, float] = {}
    try:
        return _launch(args, steps)
    finally:
        telemetry.attributes(
            **{f"tbhb.run.launch.{n}_seconds": round(t, 1) for n, t in steps.items()}
        )


def prepare_run(loaded: Settings, args: argparse.Namespace) -> Run:
    launch_profile = args.profile
    exec_profile = rotation.exec_profile_for(loaded, launch_profile)
    args.profile = exec_profile.value
    _refuse_host_names(args, loaded)
    plan.check_steer(args)
    plan.check_repo(args)
    plan.apply_spike(args, launch_profile)
    if args.model is not None:
        plan.check_model(
            plan.harness_for(args),
            args.model,
            allow_non_gemini=args.allow_non_gemini,
        )
    if exec_profile is Profile.REVIEW and not args.ref:
        args.ref = "HEAD"
    args.attr = reviews.with_brief_name(args.attr, args.profile, args.prompt_file)
    chosen = None
    if args.host is None:
        wait = time.monotonic() + loaded.launch_wait_seconds
        chosen, _ = hosts.launch_host(loaded, args, None, wait, heal=False)

    def _apply_and_check(sel: rotation.Selection) -> None:
        rotation.apply(args, exec_profile, sel)
        plan.check_steer(args)

    selection = rotation.select(loaded, launch_profile, args, check=_apply_and_check)
    run = driver_launch.prepare(loaded, args, host=chosen)
    run.launch_profile, run.overrides = launch_profile, selection.overrides
    return run


def _launch(args: argparse.Namespace, steps: dict[str, float]) -> int:
    began = perf_counter()
    loaded = settings.load()
    _refuse_afakt_host(loaded, args)
    run = prepare_run(loaded, args)
    run.request = plan.with_attributes(run.request, args.attr)
    driver_launch.launch_attributes(run)
    review = run.request.profile is Profile.REVIEW
    if review:
        _resolve_review_commit(run, args.ref)
    prompt_text = brief_inputs.checked_prompt(args)
    schema_text = brief_inputs.checked_schema(args)
    designs = (
        design_context.collect(prompt_text)
        if run.request.profile in (Profile.BUILD, Profile.REVIEW)
        else None
    )
    scan = _scan_config(run.request.profile)
    run.request = _with_size_exempt(run.request)
    bundle, run.cli_commit, run.cli_sha256 = cli_bundle.installed()
    steps["prepare"] = perf_counter() - began
    deadline = time.monotonic() + loaded.launch_wait_seconds
    # The launch ships its own bundle, so the host is judged but never healed.
    with _step(steps, "admit"):
        _admit(loaded, args, run, deadline)
    telemetry.attributes(**hosts.reading_attributes(run.admission))
    claiming = time.monotonic()
    _claim(loaded, run, review=review)
    # Waiting for other launches takes nothing from the time to start this one.
    deadline += time.monotonic() - claiming
    body = json.dumps(request.to_dict(run.request))
    inputs = transport.Inputs(
        body, prompt_text, schema_text, run.owner, designs=designs
    )
    try:
        shipping = time.monotonic()
        with _step(steps, "ship"):
            ship.send(
                loaded, run.host, run, bundle, inputs, deadline - shipping, scan.text
            )
        confirming = time.monotonic()
        _confirm(loaded, run)
        deadline += time.monotonic() - confirming
        owner = transport.Stdin(run.owner, f"{time.monotonic() - shipping}\n".encode())
        cmd = bootstrap.start(
            run.name,
            loaded.sockets_dir,
            run.host.name,
            (run.cli_sha256, scan.sha256),
            steer=args.steer,
        )
        with _step(steps, "start"):
            transport.call(
                loaded, run.host, cmd, owner, timeout=deadline - time.monotonic()
            )
    except transport.CollisionError:
        metadata.use_own(run, lambda p: metadata.archive_metadata(p, run.started))
        raise
    except ssh.TransportError as exc:
        _confirm(loaded, run)
        return startup.start_error(loaded, run, exc)
    with _step(steps, "poll"):
        try:
            return startup.poll_launch(loaded, run, deadline)
        except transport.CollisionError:
            metadata.not_owner(run)
        except ssh.TransportError:
            return startup.unconfirmed(loaded, run, "unreachable")


def main(argv: list[str], prog: str) -> int:
    args = arguments.parse(build_parser(prog), argv)
    if isinstance(args, int):
        return args
    try:
        stopped = dispatch.refuse_while_stopped()
        result = _execute(args) if stopped is None else stopped
    except hosts.NoHostError as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return _NO_HOST
    except _REFUSALS as exc:
        raise Invalid(str(exc)) from exc
    if stopped is None:
        outcome = {"tbhb.agent.outcome": "ok" if result == 0 else "failed"}
        if result in _REFUSED_EXITS:
            outcome = {
                "tbhb.agent.outcome": "refused",
                "tbhb.agent.reason": _REFUSED_EXITS[result],
            }
        telemetry.attributes(**outcome)
    return result
