"""Coordinate the stages of a host run and its completion."""

import math
import os
import shutil
import subprocess  # nosec B404
import time
from contextlib import ExitStack, suppress
from pathlib import Path
from typing import TYPE_CHECKING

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
from tbhbdev.agent.model import SPIKE_ROLE, Harness, Invalid, Profile
from tbhbdev.agent.run_host import (
    afakt,
    completion,
    design_report,
    environment,
    harness,
    preflight,
    publication,
    run_usage,
    spike,
    sweep_first,
    tool_use,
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

if TYPE_CHECKING:
    from collections.abc import Callable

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
            if not run.request.no_tools:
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
                        completion.write_terminal(run.files, rc, str(exc))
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
        prepared = _prepare(run)
        run.setup_steps.update(prepared.setup_steps)
        completion.record_index(run, prepared, None)
        run.files.write("phase", "workspace")
        if prepared.client is None:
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
        if run.request.role == SPIKE_ROLE and prepared is not None:
            with suppress(OSError):
                spike.collect(run, Path(prepared.paths.worktree))
        rc = completion.finish(run, prepared, agent, rc)
        span.set_attribute("process.exit.code", rc)
        span.end()
    return rc


def _prepare(run: Run) -> Prepared:
    if run.host.afakt is not None:
        return afakt.prepare(run)
    preflight.preflight(run)
    return process_group.prepare(
        lambda: workspace.prepare_workspace(run),
        run.files,
        run.deadline,
        run.settings.kill_grace_seconds,
    )


def run_and_check(run: Run, prepared: Prepared, stack: ExitStack) -> int:
    try:
        exits: list[int] = []

        def launch(run: Run, prepared: Prepared, stack: ExitStack) -> int:
            if (pm := run.request.plan_model) is not None:
                rc, from_h = _run_split_build(run, prepared, stack, pm)
                if from_h:
                    exits.append(rc)
                return rc
            exits.append(harness.run_harness(run, prepared, stack))
            return exits[0]

        rc = push.run(run, prepared, stack, launch)
        result = _check(run, prepared, rc)
        if run.request.no_tools and result == 0 and tool_use.used_tool(run):
            reason = "the run used a tool"
            run.files.write("log", f"{reason}\n")
            run.end_reason = (1, reason)
            result = 1
        # The harness set the status when it exited with it and the checks left
        # it as it was. Exit 124 is the wrapper's own conversion of the harness
        # wait timeout, and the commit check can return a code of its own.
        kept = bool(exits) and exits[0] == rc == result and rc != TIMEOUT_EXIT
        run.exit_producer = "harness" if kept else "wrapper"
        return result
    finally:
        if run.waited is not None:
            run.publication_seconds = time.monotonic() - run.waited


def _sub_run(run: Run, p: str, m: str, rc: int, t0: float) -> dict[str, object]:
    out = run.files.path("plan.out" if p == "plan" else "out")
    text = completion.read_tail(out, completion.OUTPUT_LIMIT)
    return {
        "phase": p,
        "model": m,
        "exit_code": rc,
        "duration_seconds": time.monotonic() - t0,
        "usage": run_usage.parse(Harness.CLAUDE, "", text),
    }


def _run_phase(
    run: Run, phase: str, model: str, call: Callable[[], int]
) -> tuple[int, dict[str, object]]:
    started, rc = time.monotonic(), 1
    try:
        rc = call()
    except RunInterruptedError, EOFError:
        rc = 143
        raise
    except TimeoutError, subprocess.TimeoutExpired:
        rc = TIMEOUT_EXIT
        raise
    finally:
        entry = _sub_run(run, phase, model, rc, started)
        run.sub_runs.append(entry)
    return rc, entry


def _run_split_build(
    run: Run, prepared: Prepared, stack: ExitStack, plan_model: str
) -> tuple[int, bool]:
    plans_dir = runfiles.private_dir(run.files.path("plans"))
    plan_started = time.monotonic()
    limit = run_state.time_limit(run.request.timeout, run.settings.max_run_minutes)
    run.timeout_deadline = None if limit is None else plan_started + limit

    def _plan() -> int:
        with ExitStack() as ps:
            return harness.run_harness(run, prepared, ps, plan=(plan_model, plans_dir))

    plan_rc, plan_entry = _run_phase(run, "plan", plan_model, _plan)
    if plan_rc:
        return plan_rc, True
    if run.files.uncertain:
        run.files.write("log", "split build: plan group stop unproven\n")
        run.end_reason = (1, "plan group stop unproven")
        return 1, False
    plan_files = runfiles.plan_files(plans_dir)
    if len(plan_files) != 1:
        run.files.write("log", f"split build: {len(plan_files)} plan files\n")
        run.end_reason = (1, "multiple plan files" if plan_files else "no plan file")
        return 1, False
    if not plan_files[0].read_text(errors="replace").strip():
        run.files.write("log", "split build: empty plan file\n")
        run.end_reason = (1, "empty plan file")
        return 1, False
    plan_entry["plan_file"] = str(plan_files[0])
    run.files.write(
        "prompt",
        f"Carry out the plan in {plan_files[0]}. "
        "Read that plan file first and follow it to complete the build. "
        "Keep the plan path out of commits and pull request text.\n\n"
        + run.files.path("prompt").read_text(),
    )
    # The startup deadline only bounds initial launch, not the build phase.
    run.bazel_shutdown = None
    run.deadline = math.inf if run.timeout_deadline is None else run.timeout_deadline
    build_rc, _ = _run_phase(
        run,
        "build",
        run.request.model,
        lambda: harness.run_harness(run, prepared, stack),
    )
    return build_rc, True


def _check(run: Run, prepared: Prepared, rc: int) -> int:
    if run.request.role == SPIKE_ROLE:
        return spike.check(run, Path(prepared.paths.worktree), rc)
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
    if run.request.no_tools:
        run.files.write("prompt", text)
        run.files.write("phase", "brief")
        return
    needs_shims = not preflight_only and shims.needed(workspace, run.request.profile)
    if needs_shims:
        build_shims(run, workspace)
    go_context = ""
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
        go_context = go_sections.render(kind, workspace, paths, tracked.split("\0"))
    report = None
    if run.request.role == SPIKE_ROLE:
        report = str(spike.prepare(workspace))
    prompt = render.brief(
        text + go_context,
        profile=run.request.profile,
        harness=run.request.harness,
        start_ref=run.request.start_ref,
        report=report,
    )
    if run.request.profile is Profile.REVIEW:
        prompt = f"{prompt.rstrip('\n')}\n\n{design_report.section(run, text)}\n"
    design = design_context.section(
        run.files.path(DESIGNS.removeprefix(".")),
        run.tmpdir,
        workspace,
        run.request.profile,
    )
    run.files.write("prompt", prompt + design)
    if run.request.plan_model is not None and not preflight_only:
        plan = (
            f"Save exactly one Markdown plan in {run.files.path('plans')}. "
            "Use the brief below as requirements for the plan. Leave implementation "
            "and publication to the builder. Finish in plan mode after saving the plan."
            f"\n\n{text}{go_context}{design}"
        )
        runfiles.atomic(
            run.tmpdir / "plan.prompt",
            render.brief(plan, harness=run.request.harness),
        )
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
