"""Coordinate the stages of a host run and its completion."""

import math
import os
import shutil
import subprocess  # nosec B404
import time
from contextlib import ExitStack
from pathlib import Path

from tbhbdev.agent import (
    admission,
    credentials,
    design_context,
    go_sections,
    host_tools,
    process_group,
    push,
    render,
    runfiles,
    shims,
)
from tbhbdev.agent.decisions import run_state
from tbhbdev.agent.decisions.runfiles_names import DESIGNS
from tbhbdev.agent.model import Harness, Invalid, Profile
from tbhbdev.agent.run_host import (
    completion,
    design_report,
    environment,
    harness,
    preflight,
    publication,
    run_usage,
    sweep_first,
    trace,
    workspace,
)
from tbhbdev.agent.run_host.state import (
    TIMEOUT_EXIT,
    Prepared,
    Run,
    RunInterruptedError,
)
from tbhbdev.support.touches import LABELS, parse_touches

INVALID_EXIT = 202
OS_ERROR_EXIT = 203
VALUE_ERROR_EXIT = 204
SUBPROCESS_ERROR_EXIT = 205

# Invalid subclasses ValueError, so check it before ValueError.
_SETUP_FAILURES: tuple[tuple[type[Exception], int], ...] = (
    (Invalid, INVALID_EXIT),
    (subprocess.SubprocessError, SUBPROCESS_ERROR_EXIT),
    (ValueError, VALUE_ERROR_EXIT),
    (OSError, OS_ERROR_EXIT),
)


def execute(run: Run, text: str, *, preflight_only: bool = False) -> int:
    """Keep cleanup protected until the completion record is durable."""
    with host_tools.configured(run.settings, run.host.os), ExitStack() as stack:
        if not preflight_only:
            slot = (
                admission.ROOT,
                run.host,
                run.request.profile,
                run.request.max_concurrent_runs,
            )
            with run.measure_setup("caches"):
                sweep_first.run_sweep(run)
            try:
                stack.enter_context(admission.reserve(*slot))
            except admission.SlotFullError as exc:
                rc = (
                    publication.REVIEW_RESERVE
                    if str(exc).endswith("reserved for reviews")
                    else publication.SLOT_FULL
                )
                with process_group.ignore_signals():
                    try:
                        run.files.write("log", f"run refused: {exc}\n")
                    finally:
                        run.files.write("phase", "ended")
                        run.files.write("exit_producer", "gate")
                        run.files.write("exit_code", f"{rc}\n")
                return rc
        return _execute(run, text, stack, preflight_only=preflight_only)


def _execute(
    run: Run,
    text: str,
    stack: ExitStack,
    *,
    preflight_only: bool,
) -> int:
    prepared = None
    span, run.traceparent = trace.begin(run.files.name, run.launch_trace)
    rc = 1
    agent = None
    try:
        run.files.path("head").unlink(missing_ok=True)
        if not run.files.path("request.json").exists():
            run.files.receive(run.request)
        run.files.write("phase", "check")
        preflight.preflight(run)
        prepared = process_group.prepare(
            lambda: workspace.prepare_workspace(run),
            run.files,
            run.deadline,
            run.settings.kill_grace_seconds,
        )
        run.setup_steps.update(prepared.setup_steps)
        completion.record_index(run, prepared, None)
        run.files.write("phase", "workspace")
        worktree = Path(prepared.paths.worktree)
        prepare_brief(run, worktree, text, preflight_only=preflight_only)
        if prepared.delivery.signing is not None:
            agent = credentials.signing_agent(
                prepared.delivery.signing, run.tmpdir, run.deadline
            )
        if preflight_only:
            rc = harness.run_harness(run, prepared, stack, preflight_only=True)
        else:
            rc = run_and_check(run, prepared, stack)
    except TimeoutError, subprocess.TimeoutExpired:
        rc = TIMEOUT_EXIT
    except RunInterruptedError, EOFError:
        rc = 143
    except (Invalid, OSError, ValueError, subprocess.SubprocessError) as exc:
        rc = next(code for kind, code in _SETUP_FAILURES if isinstance(exc, kind))
        message = str(exc) or type(exc).__name__
        run.files.write("log", f"{message}\n")
    finally:
        stack.enter_context(process_group.ignore_signals())
        rc = completion.finish(run, prepared, agent, rc)
        span.set_attribute("process.exit.code", rc)
        span.end()
    return rc


def run_and_check(run: Run, prepared: Prepared, stack: ExitStack) -> int:
    try:
        exits: list[int] = []

        def launch(run: Run, prepared: Prepared, stack: ExitStack) -> int:
            if (plan_model := run.request.plan_model) is not None:
                split_rc, from_harness = _run_split_build(
                    run, prepared, stack, plan_model
                )
                if from_harness:
                    exits.append(split_rc)
                return split_rc
            exits.append(harness.run_harness(run, prepared, stack))
            return exits[0]

        rc = push.run(run, prepared, stack, launch)
        result = _check(run, prepared, rc)
        # The harness set the status when it exited with it and the checks left
        # it as it was. Exit 124 is the wrapper's own conversion of the harness
        # wait timeout, and the commit check can return a code of its own.
        kept = bool(exits) and exits[0] == rc == result and rc != TIMEOUT_EXIT
        run.exit_producer = "harness" if kept else "wrapper"
        return result
    finally:
        if run.waited is not None:
            run.publication_seconds = time.monotonic() - run.waited


def _sub_run(
    phase: str, model: str, rc: int, started: float, out_path: Path
) -> dict[str, object]:
    out_text = out_path.read_text(errors="replace")
    return {
        "phase": phase,
        "model": model,
        "exit_code": rc,
        "duration_seconds": time.monotonic() - started,
        "usage": run_usage.parse(Harness.CLAUDE, "", out_text),
    }


def _run_split_build(
    run: Run, prepared: Prepared, stack: ExitStack, plan_model: str
) -> tuple[int, bool]:
    plans_dir = runfiles.private_dir(run.files.path("plans"))
    plan_out, plan_started = run.files.path("plan.out"), time.monotonic()
    limit = run_state.time_limit(run.request.timeout, run.settings.max_run_minutes)
    if limit is not None:
        run.timeout_deadline = plan_started + limit
    with ExitStack() as plan_stack:
        plan_rc = harness.run_harness(
            run, prepared, plan_stack, plan=(plan_model, plans_dir)
        )
    plan_entry = _sub_run("plan", plan_model, plan_rc, plan_started, plan_out)
    run.sub_runs.append(plan_entry)
    if plan_rc:
        return plan_rc, True
    plan_files = sorted(
        p for p in plans_dir.iterdir() if not p.is_symlink() and p.is_file()
    )
    if len(plan_files) != 1:
        reason = "no plan file" if not plan_files else "multiple plan files"
        count = len(plan_files)
        run.files.write(
            "log",
            f"split build: planning run wrote {count} plan files in {plans_dir}\n",
        )
        run.end_reason = (1, reason)
        return 1, False
    plan_file = plan_files[0]
    plan_entry["plan_file"] = str(plan_file)
    original = run.files.path("prompt").read_text()
    run.files.write(
        "prompt",
        f"Carry out the plan in {plan_file}. "
        f"Read that plan file first and follow it to complete the build.\n\n{original}",
    )
    run.bazel_shutdown = None
    # The startup deadline only bounds initial launch, not the build phase.
    run.deadline = math.inf
    build_started = time.monotonic()
    build_rc = harness.run_harness(run, prepared, stack)
    out = run.files.path("out")
    run.sub_runs.append(
        _sub_run("build", run.request.model, build_rc, build_started, out)
    )
    return build_rc, True


def _check(run: Run, prepared: Prepared, rc: int) -> int:
    if rc == 0 and run.request.profile is Profile.REVIEW:
        return publication.post_review(run, prepared)
    if rc == TIMEOUT_EXIT and run.request.profile is Profile.BUILD:
        return publication.report_push_failure(
            run, prepared, rc, "build cutoff reached"
        )
    return publication.require_commit(run, prepared, rc)


def prepare_brief(
    run: Run, workspace: Path, text: str, *, preflight_only: bool
) -> None:
    needs_shims = not preflight_only and shims.needed(workspace, run.request.profile)
    if needs_shims:
        build_shims(run, workspace)
    prompt = render.brief(
        text,
        profile=run.request.profile,
        harness=run.request.harness,
        start_ref=run.request.start_ref,
    )
    if (
        evaluation := go_sections.evaluation(
            run.request, active=go_sections.live(workspace)
        )
    ) is not None:
        kind, _ = evaluation
        snapshot = (workspace / go_sections.SNAPSHOT).read_text(encoding="utf-8")
        changed, tracked = snapshot.split("\0\0", maxsplit=1)
        paths = changed.split("\0")
        if kind == "build" or any(
            line.startswith(LABELS) for line in text.splitlines()
        ):
            # Only literal path suggestions inform Go brief selection.
            paths.extend(path.partition(":")[0] for path in parse_touches(text))
        prompt += go_sections.render(kind, workspace, paths, tracked.split("\0"))
    if run.request.profile is Profile.REVIEW:
        prompt = f"{prompt.rstrip('\n')}\n\n{design_report.section(run, text)}\n"
    prompt += design_context.section(
        run.files.path(DESIGNS.removeprefix(".")),
        run.tmpdir,
        workspace,
        run.request.profile,
    )
    run.files.write("prompt", prompt)
    if not needs_shims:
        run.files.write("phase", "brief")


def build_shims(run: Run, workspace: Path) -> None:
    if not run.host.build_shims:
        message = (
            "hook shims: the hooks need Bazel shims and this host has "
            "build_shims = false; run on another host"
        )
        raise Invalid(message)
    # Keep this phase until launch so polling uses the extra time through startup.
    run.files.write("phase", "shims")
    started = time.monotonic()
    search = ":".join(
        (
            os.environ.get("PATH", os.defpath),
            environment.tool_path(run.settings, run.host, str(run.home)),
        )
    )
    tool = shutil.which("bazelisk", path=search) or shutil.which("bazel", path=search)
    shims.build(workspace, tool)
    elapsed = time.monotonic() - started
    run.setup_steps["hooks"] = run.setup_steps.get("hooks", 0.0) + elapsed
    run.deadline += elapsed
