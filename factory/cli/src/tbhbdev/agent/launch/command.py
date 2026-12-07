"""The driver entry point for a bundled agent launch."""

import argparse
import json
import sys
import time
from dataclasses import replace
from importlib import metadata as pkg

from tbhbdev import secrets, telemetry, userconfig
from tbhbdev.agent import cli_bundle, host_tools, settings, transport
from tbhbdev.agent.decisions import request
from tbhbdev.agent.driver import (
    arguments,
    design_report,
    dispatch,
    hosts,
    metadata,
    reviews,
    startup,
)
from tbhbdev.agent.driver import inputs as brief_inputs
from tbhbdev.agent.driver import launch as driver_launch
from tbhbdev.agent.driver.decisions.output import sandbox
from tbhbdev.agent.launch import ship, usage
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.launch.decisions import launch as plan
from tbhbdev.agent.model import Invalid, Profile, RunRequest, Settings
from tbhbdev.agent.run_host.publication import REVIEW_RESERVE, SLOT_FULL
from tbhbdev.config import host_names
from tbhbdev.identity import worker_identity
from tbhbdev.scan_config import source

_OPTIONAL = ("--ref", "--start-ref", "--reason", "--claude-profile")
_EXTRA = ("--unsandboxed", "--schema", "--variant", "--role", "--job-kind")
_REFUSED_EXITS = {SLOT_FULL: "slot-full", REVIEW_RESERVE: "reserve"}
_REFUSALS = (userconfig.ConfigError, OSError, ValueError, pkg.PackageNotFoundError)


def build_parser(prog: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog=prog)
    for flag in ("--host", "--model", "--effort"):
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
    p.add_argument("--timeout", type=arguments.duration)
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


def _brief(args: argparse.Namespace, request: RunRequest) -> str:
    """The checked brief; a review brief also gets the design report for its commit."""
    text = brief_inputs.checked_prompt(args)
    if request.profile is not Profile.REVIEW or request.commit is None:
        return text
    return design_report.with_report(text, request.repo, request.commit)


def _execute(args: argparse.Namespace) -> int:
    loaded = settings.load()
    _refuse_host_names(args, loaded)
    plan.check_steer(args)
    plan.check_repo(args)
    if args.profile == "review" and not args.ref:
        args.ref = "HEAD"
    args.attr = reviews.with_brief_name(args.attr, args.profile, args.prompt_file)
    run = driver_launch.prepare(loaded, args)
    usage.check_launch_usage(run.request)
    run.request = plan.with_attributes(run.request, args.attr)
    driver_launch.launch_attributes(run)
    review = run.request.profile is Profile.REVIEW
    if review:
        # The run host's account can't read a private repository; this one can.
        listed = plan.COMMIT.fullmatch(args.ref) is None
        refs = driver_launch.listing(run.request.repo, args.ref) if listed else ""
        run.request = replace(run.request, commit=plan.resolve_ref(args.ref, refs))
    prompt_text = _brief(args, run.request)
    schema_text = brief_inputs.checked_schema(args)
    scan = _scan_config(run.request.profile)
    bundle, run.cli_commit, run.cli_sha256 = cli_bundle.installed()
    deadline = time.monotonic() + loaded.launch_wait_seconds
    # The launch ships its own bundle, so the host is judged but never healed.
    _, run.admission = hosts.launch_host(loaded, args, run, deadline, heal=False)
    telemetry.attributes(**hosts.reading_attributes(run.admission))
    with metadata.launch_lock():
        if review:
            reviews.refuse_live_duplicate(loaded, run)
        reviews.refuse_live_duplicate_build(loaded, run)
        metadata.save(run)
    body = json.dumps(request.to_dict(run.request))
    inputs = transport.Inputs(body, prompt_text, schema_text, run.owner)
    try:
        left = deadline - time.monotonic()
        ship.send(loaded, run.host, run, bundle, inputs, left, scan.text)
        cmd = bootstrap.start(
            run.name,
            loaded.sockets_dir,
            run.host.name,
            (run.cli_sha256, scan.sha256),
            steer=args.steer,
        )
        owner = transport.Stdin(run.owner)
        transport.call(
            loaded, run.host, cmd, owner, timeout=deadline - time.monotonic()
        )
    except transport.CollisionError:
        metadata.archive_metadata(metadata.metadata_path(run.name), run.started)
        raise
    except transport.TransportError:
        startup.recover_transfer(loaded, run)
        tail = sandbox(run.request.authorized_by)
        msg = f"{run.name}: launch unconfirmed host={run.host.name}"
        print(f"{msg} phase=unreachable{tail}")
        return 75
    try:
        return startup.poll_launch(loaded, run, deadline)
    except transport.CollisionError:
        metadata.not_owner(run)
    except transport.TransportError:
        return startup.unconfirmed(loaded, run, "unreachable")


def main(argv: list[str], prog: str) -> int:
    has_host = any(
        arg in {"-h", "--help", "--host"} or arg.startswith("--host=") for arg in argv
    )
    if not has_host:
        message = "--host is required"
        raise Invalid(message)
    try:
        args = build_parser(prog).parse_args(argv)
    except SystemExit as exc:
        return int(exc.code or 0)
    try:
        stopped = dispatch.refuse_while_stopped()
        result = _execute(args) if stopped is None else stopped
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
