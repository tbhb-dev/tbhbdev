"""Launch the harness and shut down its process group."""

import dataclasses
import json
import re
import subprocess  # nosec B404
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import TYPE_CHECKING, TextIO

from tbhbdev.agent import (
    app_server,
    bazel_servers,
    gh_refresh,
    process_group,
    run_stop_hook,
    runfiles,
)
from tbhbdev.agent.bundle import home
from tbhbdev.agent.decisions import run_state
from tbhbdev.agent.model import AgyPolicy, Harness, Invalid, Policy, Profile, RunPaths
from tbhbdev.agent.run_host import (
    agy,
    bazel_shutdown,
    command_line,
    environment,
    preflight,
    run_usage,
    telemetry,
    trace,
)
from tbhbdev.agent.run_host.state import TIMEOUT_EXIT, RunInterruptedError
from tbhbdev.bazel import build_events
from tbhbdev.identity import storage
from tbhbdev.identity.commit.policy import RUN_MODEL_ENV
from tbhbdev.identity.records import sha256_64
from tbhbdev.identity.sessions import LAUNCH_FILE
from tbhbdev.identity.trailers import utc
from tbhbdev.install.hooks import run_hooks
from tbhbdev.support import host_tools
from tbhbdev.support.files import open_log
from tbhbdev.support.model import LAUNCH_VERSION_ENV

if TYPE_CHECKING:
    from tbhbdev.agent.model import RunRequest
    from tbhbdev.agent.run_host.state import Prepared, Run


def _timeout_expired(run: Run, *, deadline: bool = False, skip: bool = False) -> bool:
    if skip:
        return False
    if run.files.path("stop").exists(follow_symlinks=False):
        raise RunInterruptedError
    if run.timeout_deadline is not None and time.monotonic() >= run.timeout_deadline:
        with suppress(OSError):
            run.files.write("log", f"harness exited {TIMEOUT_EXIT}\n")
        return True
    if deadline and time.monotonic() >= run.deadline:
        raise TimeoutError
    return False


def _phase_inputs(
    run: Run, prepared: Prepared, plan: tuple[str, Path] | None
) -> tuple[RunRequest, RunPaths, str | None, str]:
    if plan is None:
        return run.request, prepared.paths, prepared.start, "out"
    req = dataclasses.replace(run.request, model=plan[0])
    paths = dataclasses.replace(prepared.paths, plans_dir=str(plan[1]))
    return req, paths, None, "plan.out"


def _harness_env(
    run: Run,
    prepared: Prepared,
    value: Policy,
    executable: str,
    plan: tuple[str, Path] | None,
) -> dict[str, str]:
    active_request, _, stop_start, _ = _phase_inputs(run, prepared, plan)
    otel = run.settings.otel_endpoint
    stop_ctx = (
        run_stop_hook.plan_context(
            prepared.paths.worktree, run.files, run.tmpdir, plan[1]
        )
        if plan is not None
        else run_stop_hook.run_context(
            active_request, prepared.paths.worktree, run.files, run.tmpdir, stop_start
        )
    )
    return (
        value.env
        | prepared.delivery.env
        | telemetry.resource_attributes(
            otel, active_request, host=run.host.name, run_name=run.files.name
        )
        | (
            {"TBHB_TELEMETRY_ENDPOINT": otel.removesuffix("/")}
            if otel is not None
            else {}
        )
        | telemetry.claude_export(otel, run.request.harness)
        | {RUN_MODEL_ENV: active_request.model}
        | launch_version(executable, deadline=run.timeout_deadline)
        | trace.environment(run.files.name, run.traceparent)
        | {build_events.COUNTS_ENV: str(run.files.path(build_events.COUNTS_SUFFIX))}
        | {run_stop_hook.ENV: json.dumps(stop_ctx)}
    )


def _open_streams(
    run: Run, stack: ExitStack, out_name: str, plan: tuple[str, Path] | None
) -> tuple[TextIO, TextIO | None, tuple[TextIO, TextIO, TextIO]]:
    out = stack.enter_context(run.files.path(out_name).open("w"))
    events = (
        stack.enter_context(
            (run.tmpdir / "agy-output.jsonl").open(
                "w+", encoding="utf-8", errors="replace"
            )
        )
        if run.request.harness is Harness.AGY
        else None
    )
    prompt = stack.enter_context(
        (run.tmpdir / "plan.prompt" if plan else run.files.path("prompt")).open()
    )
    streams = (
        prompt,
        events if events is not None else out,
        stack.enter_context(open_log(run.files.path("log"))),
    )
    return out, events, streams


def _command(
    run: Run,
    prepared: Prepared,
    plan: tuple[str, Path] | None,
    *,
    preflight_only: bool,
) -> tuple[tuple[str, ...], dict[str, str]]:
    """What to start, and its whole environment."""
    if prepared.client is not None:
        env = {"HOME": prepared.paths.home, "PATH": host_tools.search()}
        return prepared.client, env
    _, paths, _, _ = _phase_inputs(run, prepared, plan)
    value, executable = preflight.resolve_harness(run, paths, install=not run.sub_runs)
    command = harness_command(run, prepared, value, executable, plan=plan)
    if preflight_only:
        log_hook_tools(run, prepared.paths)
        return command, value.env
    env = _harness_env(run, prepared, value, executable, plan)
    log_argv(run, command)
    if run.steer:
        socket = app_server.socket_path(run.files.root, run.files.name)
        command = app_server.launch_command(command, socket)
    return command, env


def run_harness(
    run: Run,
    prepared: Prepared,
    stack: ExitStack,
    *,
    preflight_only: bool = False,
    plan: tuple[str, Path] | None = None,
) -> int:
    starting = time.monotonic()
    if _timeout_expired(run, skip=preflight_only):
        return TIMEOUT_EXIT
    _, _, _, out_name = _phase_inputs(run, prepared, plan)
    command, env = _command(run, prepared, plan, preflight_only=preflight_only)
    if preflight_only:
        run.files.write("log", f"preflight ok: {command[0]}\n")
        return 0
    out, events, streams = _open_streams(run, stack, out_name, plan)
    if _timeout_expired(run, deadline=True):
        return TIMEOUT_EXIT
    child, launched, rc = None, 0.0, 143

    def started(value: subprocess.Popen[str]) -> None:
        nonlocal child, launched
        child = value
        launched = time.monotonic()
        if run.setup_seconds is None:
            run.setup_seconds, run.setup_steps["harness_start"] = (
                launched - run.begun,
                launched - starting,
            )
        process_group.record(run.files, child.pid)
        run.files.write("launched", "\n")

    if token := prepared.delivery.gh_token:
        creds = run.settings.credentials
        account = next(c for c in creds if c.account == run.request.account)
        gh = run.tmpdir / environment.GH_CONFIG_SUBDIR
        stack.enter_context(gh_refresh.serve(gh, run.request, account, token))
    if _timeout_expired(run, deadline=True, skip=not token):
        return TIMEOUT_EXIT
    start = time.time_ns()
    try:
        with process_group.defer_signals():
            _record_run(
                run,
                Path(prepared.paths.worktree),
                env.get(LAUNCH_VERSION_ENV),
            )
            child = process_group.launch_owned(
                process_group.Launch(command, env, prepared.paths.worktree, streams),
                started=started,
            )
        run.files.write("phase", "running")
        rc = wait_harness(run, child)
        return rc
    finally:
        sig = {False: process_group.ignore_signals, True: process_group.defer_signals}
        stack.enter_context(sig[plan is not None]())
        if child is not None:
            run.waited, end = time.monotonic(), time.time_ns()
            run.model_seconds = (run.model_seconds or 0.0) + (run.waited - launched)
            _stop_harness(run, prepared, child, handoff=plan is not None)
            if events is not None and child.poll() is not None:
                agy.finish(
                    run,
                    events,
                    out,
                    interval=(start, end),
                    rc=rc,
                    version=env.get(LAUNCH_VERSION_ENV, "other"),
                )


def launch_version(executable: str, *, deadline: float | None = None) -> dict[str, str]:
    """Read the version of the harness binary about to launch for its hooks."""
    wait = 15.0 if deadline is None else min(15.0, deadline - time.monotonic())
    if wait <= 0:
        return {}
    try:
        out = subprocess.run(  # nosec B603
            [executable, "--version"],
            capture_output=True,
            text=True,
            check=False,
            timeout=wait,
        ).stdout
    except OSError, subprocess.SubprocessError:
        return {}
    found = re.search(r"\b\d+\.\d+\.\d+\b", out)
    return {LAUNCH_VERSION_ENV: found.group()} if found else {}


def _record_run(run: Run, workspace: Path, harness_version: str | None) -> None:
    """Make the run available for the workspace's first root session to claim."""
    state = storage.state_dir(workspace)
    if state is None:
        if run.request.profile is Profile.REVIEW:
            message = "review workspace has no git identity store"
            raise Invalid(message)
        return
    record: dict[str, object] = {
        "run": sha256_64(run.files.name),
        "started_at": utc(time.time()),
    }
    if harness_version:
        record["harness_version"] = harness_version
    storage.write_json(state / LAUNCH_FILE, record)


def harness_command(
    run: Run,
    prepared: Prepared,
    value: Policy,
    executable: str,
    *,
    plan: tuple[str, Path] | None = None,
) -> tuple[str, ...]:
    req = dataclasses.replace(run.request, model=plan[0]) if plan else run.request
    paths = prepared.paths
    text = run.files.path("prompt").read_text()
    project = (
        _agy_project(run, prepared) if isinstance(value.detail, AgyPolicy) else None
    )
    schema = run.files.path("schema.json")
    has_schema = schema.is_file()
    schema_text = None if plan else (schema.read_text() if has_schema else None)
    return command_line.harness(
        req,
        value,
        worktree=paths.worktree,
        executable=executable,
        final_message=str(run.tmpdir / "out.final"),
        stop_hooks=run_hooks("claude", program=home.program())
        if run.request.harness is Harness.CLAUDE
        else {},
        agy_project=project,
        agy_brief=text,
        schema_file=str(schema) if schema_text is not None else None,
        schema_text=schema_text,
        json_output=has_schema,
        permission_mode="plan" if plan else "bypassPermissions",
    )


def _agy_project(run: Run, prepared: Prepared) -> str:
    """Keep the run's project inside its private temp directory."""
    path = run.tmpdir / "agy-project.json"
    timeout = run_state.time_limit(run.request.timeout, run.settings.max_run_minutes)
    runfiles.atomic(
        path,
        command_line.agy_project(
            run.files.name,
            prepared.paths.worktree,
            run.settings.agy_timeout_seconds if timeout is None else timeout,
        ),
    )
    return str(path)


def log_hook_tools(run: Run, paths: RunPaths) -> None:
    status = (
        "present"
        if (Path(paths.worktree) / ".bazel_env" / "bin").is_dir()
        else "missing; commit hooks that call .bazel_env/bin will fail in this run"
    )
    run.files.write("log", f"preflight: .bazel_env {status}\n")


def log_argv(run: Run, command: tuple[str, ...]) -> None:
    if run.request.harness is Harness.CODEX:
        # A failed log write must not stop the run, as with the cleanup notices.
        with suppress(OSError):
            run.files.write("log", telemetry.argv_log_line(command) + "\n")


def wait_harness(run: Run, child: subprocess.Popen[str]) -> int:
    limit = run_state.time_limit(run.request.timeout, run.settings.max_run_minutes)
    dl = run.timeout_deadline
    wait = limit if dl is None else max(0.0, dl - time.monotonic())
    try:
        rc = run_state.exit_status(child.wait(timeout=wait))
    except subprocess.TimeoutExpired:
        rc = TIMEOUT_EXIT
    if rc:
        with suppress(OSError):
            run.files.write("log", f"harness exited {rc}\n")
        if line := _limit_log_line(run):
            with suppress(OSError):
                run.files.write("log", line)
    return rc


def _limit_log_line(run: Run) -> str | None:
    """Format the provider limit notice from the run output, if one was written."""
    out_path = (
        o if (o := run.files.path("out")).is_file() else run.files.path("plan.out")
    )
    with suppress(OSError):
        with out_path.open("rb") as stream:
            out = stream.read(run_usage.LOG_TAIL_BYTES).decode(errors="replace")
        if notice := run_usage.limit_notice(out):
            resets = notice["resets"]
            suffix = f" (resets {resets})" if resets else ""
            return f"limit: {notice['limit']}{suffix}\n"
    return None


def _stop_harness(
    run: Run, prepared: Prepared, child: subprocess.Popen[str], *, handoff: bool = False
) -> bool:
    with suppress(OSError):
        run.files.write("phase", "handoff" if handoff else "exited")
    # Capture ancestry before stopping the harness. Stop Bazel afterwards so
    # the harness cannot restart its server during cleanup.
    servers = None
    with suppress(Exception):
        servers = bazel_servers.find(Path(prepared.paths.worktree), child.pid)
    stopped = process_group.stop_owned(
        run.files, child.pid, run.settings.kill_grace_seconds, child.poll
    )
    with suppress(Exception):
        run.bazel_shutdown = bazel_shutdown.shutdown_bazel(
            run, prepared, servers=servers
        )
    if stopped:
        with suppress(OSError, subprocess.SubprocessError):
            child.wait()
            run.files.write("phase", "handoff" if handoff else "stopped")
        if run.request.harness is Harness.CODEX:
            with suppress(FileNotFoundError):
                runfiles.copy_final(
                    run.tmpdir / "out.final", run.files.path("out.final")
                )
    return stopped
