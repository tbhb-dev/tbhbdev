"""Write the final outcome after bounded host cleanup."""

import dataclasses
import hashlib
import json
import os
import re
import time
from contextlib import ExitStack, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING
lazy import subprocess  # nosec B404

from tbhbdev.agent import process_group, rescue, runfiles
from tbhbdev.agent.model import Harness, Invalid
from tbhbdev.agent.run_host import (
    auth,
    bazel_cache,
    bazel_shutdown,
    publication,
    record_export,
    run_usage,
    trace,
    usage_slices,
)
from tbhbdev.agent.run_host.index import IndexRun, index_entry
from tbhbdev.agent.run_host.paths import planned_paths
from tbhbdev.agent.run_host.state import SETUP_STEPS
from tbhbdev.bazel import build_events
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from collections.abc import Iterator

    from tbhbdev.agent.run_host.state import Prepared, Run

OUTPUT_LIMIT = 4 * 1024 * 1024
_ERROR_TAIL_BYTES = 256 * 1024
_ERROR_TAIL_LINES = 20
_ERROR_TAIL_LINE_CHARS = 300
_RC_REASONS = {0: "ok", 124: "timeout", 143: "terminated"}
# A harness that hit a retryable provider quota logs this error line (HTTP 429).
_QUOTA_ERROR = re.compile(r"RESOURCE_EXHAUSTED \(code 429\)")
_BAZEL_LOG_PREFIXES = ("bazel shutdown:", "bazel cleanup:")


def finish(
    run: Run, prepared: Prepared | None, agent: subprocess.Popen[str] | None, rc: int
) -> int:
    bazel = ""
    cleanup: dict[str, int] = {}
    try:
        try:
            reason = auth.finish_auth(run, prepared)
            if reason is not None:
                rc = 1
                run.exit_producer = "wrapper"
                run.files.write("log", reason)
        except OSError, ValueError:
            rc = 1
            run.exit_producer = "wrapper"
            run.files.write("log", "codex auth write-back failed\n")
    finally:
        try:
            if agent is not None and auth.stop_agent(agent) is False:
                process_group.unknown(run.files)
        except OSError, Invalid:
            process_group.unknown(run.files)
        finally:
            try:
                stopped = run.bazel_shutdown
                if stopped is None:
                    stopped = bazel_shutdown.shutdown_bazel(run, prepared)
                bazel = ",".join(sorted({result for result, _ in stopped.values()}))
                cleanup = bazel_cache.cleanup_bazel(run, prepared, stopped)
            except Exception:  # noqa: BLE001 -- completion survives cleanup failures
                # Nothing from the Bazel cleanup may block the rc and completion record.
                with suppress(Exception):
                    run.files.write("log", "bazel cleanup failed\n")
            # Rescue runs first, so a reader that sees the end sees the work.
            _rescue(run, prepared, rc)
            try:
                run.files.write("phase", "unknown" if run.files.uncertain else "ended")
            except OSError:
                process_group.unknown(run.files)
            finally:
                run.files.write("exit_producer", run.exit_producer)
                _write_terminal(run, rc)
                run.files.write("exit_code", f"{rc}\n")
    try:
        audit_summary(run, prepared, rc)
    except OSError, ValueError:
        run.files.write("log", "audit summary write failed\n")
    outcome = run_outcome(run, prepared, rc)
    try:
        record_index(
            run,
            prepared,
            rc,
            bazel_shutdown=bazel or "skipped",
            bazel_cleanup=cleanup,
            **outcome,
        )
    except OSError, ValueError:
        run.files.write("log", "completion index append failed\n")
    return rc


def write_terminal(files: runfiles.RunFiles, rc: int, cause: str) -> None:
    payload = {
        "ended_at": datetime.now(UTC).isoformat(),
        "outcome": "success" if rc == 0 else "failure",
        "cause": cause,
        "exit_code": rc,
    }
    with suppress(OSError):
        files.write("terminal.json", json.dumps(payload) + "\n")


def _write_terminal(run: Run, rc: int) -> None:
    reason = run.end_reason
    cause = (
        reason[1]
        if reason is not None and rc == reason[0]
        else _RC_REASONS.get(rc, f"exit {rc}")
    )
    write_terminal(run.files, rc, cause)


def _rescue(run: Run, prepared: Prepared | None, rc: int) -> None:
    with suppress(Exception), ExitStack() as failure:
        failure.callback(run.files.write, "log", "fault publication failed\n")
        publish_fault(run, prepared, rc)
        failure.pop_all()


def publish_fault(run: Run, prepared: Prepared | None, rc: int) -> None:
    """Publish the run's work and record any existing pull request."""
    workspace = Path(prepared.paths.worktree) if prepared is not None else None
    rescue.on_fault(run, workspace, rc)
    branch = run.files.path("branch")
    if branch.is_file() and not run.files.path("pr").exists():
        publication.record_pull_request(run, branch.read_text().strip())


def audit_summary(run: Run, prepared: Prepared | None, rc: int) -> None:
    paths = planned_paths(run) if prepared is None else prepared.paths
    audit = Path(paths.audit_dir)
    files: dict[str, str] = {}
    for path in sorted(audit.rglob("*")):
        if not path.is_symlink() and path.is_file():
            with path.open("rb") as stream:
                files[path.relative_to(audit).as_posix()] = hashlib.file_digest(
                    stream, hashlib.sha256
                ).hexdigest()
    run.files.write(
        "audit.json",
        json.dumps({"exit_code": rc, "files": files}) + "\n",
    )


def record_index(
    run: Run, prepared: Prepared | None, rc: int | None, **details: object
) -> None:
    facts = IndexRun(
        run.request,
        run.files.name,
        run.host.name,
        run.started,
        prepared.paths.worktree if prepared is not None else None,
        prepared.delivery.claude_profile
        if prepared is not None
        else run.request.claude_profile,
        trace.trace_id(run.traceparent),
    )
    ended = time.time() if rc is not None else None
    record_export.append(run, index_entry(facts, rc, ended=ended) | details)


def run_outcome(run: Run, prepared: Prepared | None, rc: int) -> JSON:
    """The end record's usage, phases, published state, limit and error tail."""
    setup = run.setup_seconds
    if setup is None:
        # The run raised in setup: that is how long it ran before it stopped.
        setup = time.monotonic() - run.begun
    phases: JSON = (
        dict.fromkeys(SETUP_STEPS)
        | run.setup_steps
        | {
            "setup": setup + run.setup_steps.get("cli_bundle", 0.0),
            "model": run.model_seconds,
            "publication": run.publication_seconds,
        }
    )
    usage: JSON = dict(run_usage.unreported())
    notice: dict[str, str | None] | None = None
    tail: list[str] = []
    with suppress(Exception):
        harness = run.request.harness
        out = ""
        if harness is Harness.CLAUDE:
            out_path = run.files.path("out")
            if not out_path.is_file():
                out_path = run.files.path("plan.out")
            out = _read_tail(out_path, OUTPUT_LIMIT)
        want_tail = rc not in _RC_REASONS
        log = _read_tail(
            run.files.path("log"),
            _ERROR_TAIL_BYTES if want_tail else run_usage.LOG_TAIL_BYTES,
        )
        usage = dict(
            run_usage.parse(
                harness,
                log[-run_usage.LOG_TAIL_BYTES :],
                out,
            )
        )
        if harness is Harness.CLAUDE and usage.get("source") == run_usage.NOT_REPORTED:
            lines = _provider_lines(_claude_transcripts(run, prepared), "*.jsonl")
            usage = dict(run_usage.claude_transcript(lines))
        notice = run_usage.limit_notice(log if harness is Harness.AGY else out)
        if want_tail:
            tail = [
                line[:_ERROR_TAIL_LINE_CHARS]
                for line in log.splitlines()
                if line.strip() and not line.startswith(_BAZEL_LOG_PREFIXES)
            ][-_ERROR_TAIL_LINES:]
    published: JSON = {"branch": None, "pr": None, "publication": None}
    with suppress(Exception):
        published = {
            "branch": _read_tail(run.files.path("branch"), 256).strip() or None,
            "pr": _pr_number(_read_tail(run.files.path("pr"), 256)),
            "publication": _read_tail(run.files.path("publication"), 256).strip()
            or None,
        }
    bazel = dict.fromkeys(build_events.COUNT_KEYS, 0)
    first_bazel = None
    with suppress(OSError):
        lines = run.files.path(build_events.COUNTS_SUFFIX).read_text().splitlines()
        bazel, first_bazel = build_events.run_summary(lines)
    outcome: JSON = {
        "usage": usage,
        "usage_slices": _usage_slices(run, prepared, usage),
        "bazel": bazel,
        "first_bazel": first_bazel,
        "phase_seconds": phases,
        "published": published,
        "exit_producer": run.exit_producer,
        "end_reason": _end_reason(run.end_reason, rc, tail, notice),
    }
    if notice is not None:
        outcome["ended_for"] = dict(notice)
    if tail:
        outcome["error_tail"] = tail
    if run.sub_runs:
        outcome["runs"] = run.sub_runs
    return outcome


def _provider_lines(directory: Path, pattern: str) -> Iterator[str]:
    if directory.is_symlink() or not directory.is_dir():
        return
    for path in sorted(directory.glob(pattern)):
        if path.is_symlink() or not path.is_file():
            continue
        with suppress(OSError), path.open(encoding="utf-8", errors="replace") as stream:
            yield from stream


def _claude_transcripts(run: Run, prepared: Prepared | None) -> Path:
    paths = planned_paths(run) if prepared is None else prepared.paths
    project = re.sub(r"[^A-Za-z0-9]", "-", paths.worktree)
    return run.home / ".claude" / "projects" / project


def _provider_windows(
    run: Run, prepared: Prepared | None
) -> tuple[usage_slices.Window, ...]:
    if run.request.harness is Harness.CODEX:
        kept = (
            runfiles.state_home(run.home)
            / "tbhbdev/sessions/kept"
            / run.files.name
            / "codex"
        )
        return usage_slices.codex_windows(_provider_lines(kept, "rollout-*.jsonl"))
    if run.request.harness is Harness.CLAUDE:
        return usage_slices.claude_windows(
            _provider_lines(_claude_transcripts(run, prepared), "*.jsonl")
        )
    return ()


def _usage_slices(run: Run, prepared: Prepared | None, usage: JSON) -> list[JSON]:
    """The run's charge as account slices, one per provider reset window.

    Codex rollouts and Claude transcripts supply provider reset boundaries when
    present. Missing or uncovered evidence exports one unmeasured slice.
    """
    total = usage.get("total_tokens")
    charged = total if isinstance(total, int) else None
    span = (run.started, max(run.started, time.time()))
    windows: tuple[usage_slices.Window, ...] = ()
    with suppress(OSError):
        windows = _provider_windows(run, prepared)
    slices = usage_slices.collect(
        run.files.name,
        run.request.account,
        span,
        charged=charged,
        windows=windows,
    )
    return [dict(dataclasses.asdict(item)) for item in slices]


def _end_reason(
    explicit: tuple[int, str] | None,
    rc: int,
    tail: list[str],
    notice: dict[str, str | None] | None,
) -> str:
    """Use a recorded reason for this exit code, or infer one from the outcome."""
    if explicit is not None and rc == explicit[0]:
        return explicit[1]
    if rc in _RC_REASONS:
        return _RC_REASONS[rc]
    if any(_QUOTA_ERROR.search(line) for line in tail):
        return "quota"
    if notice is not None:
        return f"limit: {notice['limit']}"
    return tail[-1] if tail else f"exit {rc}"


def _read_tail(path: Path, limit: int) -> str:
    """The last LIMIT bytes of PATH, or "" when it cannot be read."""
    try:
        with path.open("rb") as stream:
            stream.seek(0, os.SEEK_END)
            stream.seek(max(0, stream.tell() - limit))
            return stream.read(limit).decode(errors="replace")
    except OSError:
        return ""


def _pr_number(text: str) -> int | None:
    """The number of a `pr` run file: `owner/repo#12`, or a bare `12`."""
    _, _, number = text.strip().rpartition("#")
    return int(number) if number.isascii() and number.isdigit() else None
