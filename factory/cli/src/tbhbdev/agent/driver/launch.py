"""Prepare a launch and transfer it to the selected host."""

import errno
import json
import locale
import os
import secrets
import shlex
import time
from contextlib import suppress
from dataclasses import replace
from datetime import UTC, datetime
from importlib import metadata
from pathlib import Path
from typing import TYPE_CHECKING

lazy from opentelemetry.trace.propagation.tracecontext import (
    TraceContextTextMapPropagator,
)

from tbhbdev import telemetry, version
from tbhbdev.agent import cli_bundle, transport, worktree_errors
from tbhbdev.agent.decisions import remote_host, remote_run, remote_shell, repo, request
from tbhbdev.agent.driver import startup, version_heal
from tbhbdev.agent.driver.decisions.hosts import select_host
from tbhbdev.agent.driver.decisions.metadata import Run, check_name
from tbhbdev.agent.driver.decisions.output import sandbox
from tbhbdev.agent.driver.hosts import launch_host
from tbhbdev.agent.driver.inputs import checked_prompt, checked_schema
from tbhbdev.agent.driver.metadata import (
    archive_metadata,
    launch_lock,
    metadata_path,
    not_owner,
    save,
)
from tbhbdev.agent.driver.reviews import refuse_live_duplicate
from tbhbdev.agent.launch import launcher
from tbhbdev.agent.launch.decisions import launch as plan
from tbhbdev.agent.launch.decisions.launcher import check as check_launcher
from tbhbdev.agent.model import Invalid, Profile
from tbhbdev.support import process

if TYPE_CHECKING:
    import argparse

    from tbhbdev.agent.model import Host, Settings


_LOOKUP_SECONDS = 30
# The launching account's HTTPS credential: `gh` reads its own config.
_CREDENTIAL_HELPER = "credential.helper=!gh auth git-credential"
_LOOKUP_ENV = (
    "HOME",
    "GH_CONFIG_DIR",
    "XDG_CONFIG_HOME",
    "HTTPS_PROXY",
    "SSL_CERT_FILE",
    "GIT_SSL_CAINFO",
)


def listing(repository: str, ref: str) -> str:
    """The `ls-remote` lines for REF and its peeled tag, as the launching account."""
    git_host, owner, project = repo.parts(repository)
    url = f"https://{git_host}/{owner}/{project}.git"
    command = [
        transport.executable("git"),
        *shlex.split(remote_shell.GIT_FLAGS)[1:],
        "-c",
        _CREDENTIAL_HELPER,
        "ls-remote",
        "--exit-code",
        "--",
        url,
        ref,
        ref + "^{}",
    ]
    env = {key: os.environ[key] for key in _LOOKUP_ENV if key in os.environ}
    env.update(
        PATH=os.pathsep.join(
            ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin")
        ),
        LANG="C",
        LC_ALL="C",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_CONFIG_NOSYSTEM="1",
        GIT_ASKPASS="/bin/false",
    )
    done = process.run(
        command,
        cwd=Path("/"),
        timeout=_LOOKUP_SECONDS,
        options=process.Options(env=env),
    )
    if done.outcome is process.Outcome.TIMED_OUT:
        message = f"ref lookup timed out after {_LOOKUP_SECONDS} seconds"
        raise Invalid(message)
    if done.outcome is process.Outcome.MISSING:
        raise FileNotFoundError(errno.ENOENT, os.strerror(errno.ENOENT), command[0])
    encoding = locale.getpreferredencoding(do_setlocale=False)
    if done.returncode:
        detail = (
            worktree_errors.safe_stderr_detail(done.stderr.decode(encoding))
            or "no error output"
        )
        message = f"ref lookup failed ({done.returncode}): {detail}"
        raise Invalid(message)
    return done.stdout.decode(encoding)


def prepare(
    settings: Settings, args: argparse.Namespace, *, host: Host | None = None
) -> Run:
    check_name(args.name)
    if host is None:
        host = select_host(settings, args.host, args.account)
    reviewer = plan.check_options(args, Profile(args.profile))
    launched_by = launcher.session(args.worker_workflow, settings.worker_path)
    if reviewer:
        check_launcher(launched_by[0])
    run = plan.launch_request(settings, args, host)
    run = plan.check(
        run,
        settings,
        host,
        existing_name=args.name if metadata_path(args.name).exists() else None,
        ref=args.ref,
    )
    result = Run(
        args.name,
        host,
        run,
        datetime.now(UTC).isoformat(),
        secrets.token_hex(16),
    )
    result.launched_by = launched_by
    result.ignore_limits = args.ignore_limits
    return result


def launch_attributes(run: Run) -> None:
    telemetry.attributes(
        **{
            "tbhb.agent.host": run.host.name,
            "tbhb.agent.harness": run.request.harness.value,
            "tbhb.agent.model": run.request.model,
            "tbhb.agent.profile": run.request.profile.value,
            "tbhb.run.id": run.name,
        }
    )


def launch_traceparent() -> str | None:
    """The `traceparent` of the launch span, or None when telemetry is off."""
    carrier: dict[str, str] = {}
    TraceContextTextMapPropagator().inject(carrier)
    return carrier.get("traceparent")


def start_command(argv: tuple[str, ...], traceparent: str | None) -> tuple[str, ...]:
    """The host start command, telling the run host which launch began it."""
    if traceparent is None:
        return argv
    *head, script = argv
    return (*head, f"{script} --traceparent {traceparent}")


def execute(settings: Settings, args: argparse.Namespace) -> int:
    plan.check_steer(args)
    run = prepare(settings, args) if args.host is not None else None
    if run is not None:
        launch_attributes(run)
    prompt = checked_prompt(args)
    schema = checked_schema(args)
    deadline = time.monotonic() + settings.launch_wait_seconds
    host, reading = launch_host(settings, args, run, deadline)
    if run is None:
        run = prepare(settings, args, host=host)
        launch_attributes(run)
    run.admission = reading
    ref = plan.ref_for(run.request.profile, args.ref)
    pinned = run.request.profile in {Profile.REVIEW, Profile.READ}
    resolve = pinned and plan.COMMIT.fullmatch(ref) is None
    local_version = version.line()
    script = remote_host.installed(run.host)
    preflight = transport.shell(
        settings, run.host, script, timeout=deadline - time.monotonic()
    )
    host_version = preflight.partition("\n")[0]
    mismatch = version_heal.check(settings, run.host, local_version, host_version)
    if mismatch is not None:
        deadline = time.monotonic() + settings.launch_wait_seconds
        preflight = transport.shell(
            settings, run.host, script, timeout=deadline - time.monotonic()
        )
        host_version = preflight.partition("\n")[0]
        plan.check_retry(local_version, host_version, mismatch)
    # The run host's account can't read a private repository; this one can.
    refs = listing(run.request.repo, ref) if resolve else ""
    if pinned:
        run.request = replace(run.request, commit=plan.resolve_ref(ref, refs))
    with suppress(Invalid, OSError, metadata.PackageNotFoundError):
        bundle, run.cli_commit, run.cli_sha256 = cli_bundle.installed()
        del bundle
    with launch_lock():
        if run.request.profile is Profile.REVIEW:
            refuse_live_duplicate(settings, run)
        save(run)
    try:
        transport.stream(
            settings,
            run.host,
            run.name,
            inputs=transport.Inputs(
                json.dumps(request.to_dict(run.request)), prompt, schema, run.owner
            ),
            timeout=deadline - time.monotonic(),
        )
        transport.call(
            settings,
            run.host,
            start_command(
                remote_run.start(
                    run.name, settings.sockets_dir, run.host, steer=args.steer
                ),
                launch_traceparent(),
            ),
            transport.Stdin(run.owner),
            timeout=deadline - time.monotonic(),
        )
    except transport.CollisionError:
        archive_metadata(metadata_path(run.name), run.started)
        raise
    except transport.TransportError:
        startup.recover_transfer(settings, run)
        print(
            f"{run.name}: launch unconfirmed host={run.host.name} phase=unreachable"
            + sandbox(run.request.authorized_by)
        )
        return 75
    try:
        return startup.poll_launch(settings, run, deadline)
    except transport.CollisionError:
        not_owner(run)
    except transport.TransportError:
        return startup.unconfirmed(settings, run, "unreachable")
