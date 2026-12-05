"""Read failed CI jobs and logs for a fix brief."""

import re
from datetime import datetime
from typing import Literal, NamedTuple, TypedDict

KEEP = re.compile(
    r"HTTP (Error )?5\d\d|TLS handshake|i/o timeout|shards?|FAIL|ERROR|[Ee]rror[: ]|"
    r"assert|Traceback|timed out|TIMEOUT|exit code|##\[error\]|^\s*\d+ \||\^\^|"
    r"expected|not covered|Missing|below|exceeds"
)
INFRA = re.compile(
    r"HTTP (Error )?5\d\d|status code 5\d\d|TLS handshake timeout|i/o timeout|"
    r"connection reset|shards? (selected|disagree)|different target|"
    r"lost communication with the server|runner has received a shutdown signal|"
    r"No space left on device"
)
LOCAL = (
    (r"^bazel \(", "`bazelisk test <the //... labels on the FAIL lines>`"),
    (
        "branch coverage",
        "`bazelisk run //:preflight -- --check cli-coverage origin/main`",
    ),
    ("gazelle", "`bazelisk run //:gazelle`, then commit the diff it leaves"),
    (
        "pr-size",
        (
            "`bazelisk run //:preflight -- --check pr-size origin/main` "
            "(make the change smaller; never raise the limit)"
        ),
    ),
    ("prose", "`bazelisk run //:preflight -- --check prose origin/main`"),
    ("gitleaks", "`bazelisk run //:preflight -- --check gitleaks-history origin/main`"),
    (
        "design-report",
        "`bazelisk run //:preflight -- --check design-report origin/main`",
    ),
    (
        "agent-capacity",
        (
            "`bazelisk run //:preflight -- --check agent-capacity-images origin/main` "
            "or `--check agent-capacity-vulnerabilities`, whichever step failed"
        ),
    ),
)
SET_UP_FAULT = re.compile(r"HTTP (Error )?5\d\d|status code 5\d\d")
TRANSIENT_FAULT = re.compile(
    r"checksum mismatch|uv sync timed out on all|status code 618|INTERNAL_ERROR|"
    r"unexpected header|Failed to download|Failed to fetch|Unable to fetch|<\?xml"
)
MAX_RERUNS = 2
COLOR = re.compile(r"(\x1b|\^\[)\[[0-9;]*m")
TIMESTAMP = re.compile(r"^\S*\d{4}-\d\d-\d\dT[\d:.]+Z ?")
LOG_TIME = re.compile(
    r"^(?:[^\t]*\t[^\t]*\t)?\S*?(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z)"
)
TIMEOUT_EVIDENCE = re.compile(
    r"\b(?:job|step|action|operation|workflow) (?:has )?timed out\b|"
    r"\bcancell?ed (?:by|due to|because of) (?:a |the )?timeout\b|"
    r"\b(?:exceeded|exceeding) (?:the |its )?(?:(?:maximum|configured) )?"
    r"(?:execution time|time limit|timeout(?:-minutes)?)\b",
    re.IGNORECASE,
)
JOB_LIMITS = (
    (r"^affected-targets$", 30),
    (r"^bazel \(", 30),
    ("branch coverage", 30),
    ("gazelle", 15),
    ("pr-size", 10),
    ("conclusion", 5),
)


class CheckRun(TypedDict):
    """Fields read from a GitHub REST check run."""

    id: int
    name: str
    conclusion: str | None
    head_sha: str


class Triage(NamedTuple):
    """What to do about a failed job and the text that names it."""

    action: Literal["rerun", "fix", "escalate"]
    text: str


def failed_jobs(check_runs: list[CheckRun], head: str) -> list[tuple[int, str, str]]:
    """Return the newest failed attempt of each job at the head in name order."""
    newest: dict[str, tuple[int, str, str]] = {}
    for run in check_runs:
        name, conclusion = run["name"], run["conclusion"]
        if (
            run["head_sha"] != head
            or name == "conclusion"
            or conclusion not in ("failure", "timed_out", "cancelled")
        ):
            continue
        run_id = run["id"]
        if name not in newest or run_id > newest[name][0]:
            newest[name] = (run_id, name, conclusion)
    return [newest[name] for name in sorted(newest)]


def newest_size_job(check_runs: list[CheckRun]) -> int:
    return max((run["id"] for run in check_runs if run["name"] == "pr-size"), default=0)


def _step_and_line(raw_line: str) -> tuple[str, str]:
    _, _, step_and_message = raw_line.partition("\t")
    step, tab, message = step_and_message.partition("\t")
    line = TIMESTAMP.sub("", COLOR.sub("", message if tab else raw_line)).rstrip()
    return (step if tab else ""), line


def log_lines(log: str) -> list[str]:
    """Clean matching log lines and cap their length and count."""
    kept = []
    for raw_line in log.splitlines():
        line = _step_and_line(raw_line)[1]
        if KEEP.search(line):
            kept.append(line[:260])

    limit = 50
    if len(kept) > limit:
        return [
            *kept[:20],
            f"... ({len(kept) - limit} more matching lines) ...",
            *kept[-30:],
        ]
    return kept


def infrastructure_cause(lines: list[str]) -> str | None:
    return next((line for line in lines if INFRA.search(line)), None)


def local_command(job_name: str) -> str | None:
    return next(
        (command for pattern, command in LOCAL if re.search(pattern, job_name)), None
    )


def transient_fault(log: str) -> str | None:
    """Return the first line showing a transient fault.

    A Set up step line with an HTTP 5xx counts, and so does a line in any step
    that matches TRANSIENT_FAULT.
    """
    for raw_line in log.splitlines():
        step, line = _step_and_line(raw_line)
        if TRANSIENT_FAULT.search(line) or (
            step.startswith("Set up") and SET_UP_FAULT.search(line)
        ):
            return line[:260]
    return None


def _format_duration(start: datetime | None, end: datetime | None) -> str:
    if start is None or end is None:
        return "unknown"
    seconds = max(0, int((end - start).total_seconds()))
    minutes, rem = divmod(seconds, 60)
    if not minutes:
        return f"{rem}s"
    return f"{minutes}m {rem}s" if rem else f"{minutes}m"


def _log_timestamp(raw_line: str) -> datetime | None:
    match = LOG_TIME.match(raw_line)
    return datetime.fromisoformat(match[1]) if match else None


def _collect_steps(
    log: str,
) -> dict[str, tuple[list[str], datetime | None, datetime | None]]:
    steps: dict[str, tuple[list[str], datetime | None, datetime | None]] = {}
    for raw_line in log.splitlines():
        step, line = _step_and_line(raw_line)
        if not step and not line:
            continue
        ts = _log_timestamp(raw_line)
        key = step or "unknown"
        lines, first_ts, last_ts = steps.get(key, ([], None, None))
        if line:
            lines.append(line[:260])
        steps[key] = (
            lines,
            first_ts if first_ts is not None else ts,
            ts if ts is not None else last_ts,
        )
    return steps


def _active_step(
    steps: dict[str, tuple[list[str], datetime | None, datetime | None]],
) -> str:
    non_cleanup = [
        s for s in steps if s != "Complete job" and not s.startswith("Post ")
    ]
    if non_cleanup:
        return non_cleanup[-1]
    return list(steps)[-1] if steps else "unknown"


def _has_timeout_evidence(log: str, minutes: int | None) -> bool:
    lines = log.splitlines()
    if any(TIMEOUT_EVIDENCE.search(_step_and_line(line)[1]) for line in lines):
        return True
    if minutes is None:
        return False
    timestamps = [ts for line in lines if (ts := _log_timestamp(line)) is not None]
    return (
        bool(timestamps)
        and (max(timestamps) - min(timestamps)).total_seconds() >= (minutes - 2) * 60
    )


def _cancelled_summary(name: str, log: str) -> str:
    steps = _collect_steps(log)
    chosen = _active_step(steps)
    step_lines, first_ts, last_ts = steps.get(chosen, ([], None, None))
    duration = _format_duration(first_ts, last_ts)
    minutes = next(
        (limit for pattern, limit in JOB_LIMITS if re.search(pattern, name)), None
    )
    limit = f"{minutes}m" if minutes is not None else "unknown"
    cause = " by timeout" if _has_timeout_evidence(log, minutes) else ""
    header = f"job cancelled{cause} (step {chosen}, duration {duration}, limit {limit})"
    return "\n".join([header, *step_lines[-10:]])


def triage(
    check_runs: list[CheckRun], head: str, logs: dict[int, str], reruns: int
) -> Triage | None:
    """Decide on the first failed job at the head and quote only that job.

    A transient fault reruns the failed jobs up to MAX_RERUNS times with no
    fix run, then escalates.
    """
    jobs = failed_jobs(check_runs, head)
    if not jobs:
        return None
    run_id, name, conclusion = jobs[0]
    log = logs[run_id]
    prefix = f"check run {run_id}, job {name}: "
    if (cause := transient_fault(log)) is not None:
        return Triage("rerun" if reruns < MAX_RERUNS else "escalate", prefix + cause)
    if conclusion == "cancelled":
        return Triage("fix", prefix + _cancelled_summary(name, log))
    return Triage("fix", prefix + ("\n".join(log_lines(log)) or conclusion))
