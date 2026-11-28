"""Read failed CI jobs and logs for a fix brief."""

import re
from typing import TypedDict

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
COLOR = re.compile(r"(\x1b|\^\[)\[[0-9;]*m")
TIMESTAMP = re.compile(r"^\S*\d{4}-\d\d-\d\dT[\d:.]+Z ?")


class CheckRun(TypedDict):
    """Fields read from a GitHub REST check run."""

    id: int
    name: str
    conclusion: str | None


def failed_jobs(check_runs: list[CheckRun]) -> list[tuple[int, str, str]]:
    """Return the newest failed attempt of each job in name order."""
    newest: dict[str, tuple[int, str, str]] = {}
    for run in check_runs:
        name, conclusion = run["name"], run["conclusion"]
        if name == "conclusion" or conclusion not in (
            "failure",
            "timed_out",
            "cancelled",
        ):
            continue
        run_id = run["id"]
        if name not in newest or run_id > newest[name][0]:
            newest[name] = (run_id, name, conclusion)
    return [newest[name] for name in sorted(newest)]


def newest_size_job(check_runs: list[CheckRun]) -> int:
    return max((run["id"] for run in check_runs if run["name"] == "pr-size"), default=0)


def log_lines(log: str) -> list[str]:
    """Clean matching log lines and cap their length and count."""
    kept = []
    for raw_line in log.splitlines():
        _, _, step_and_message = raw_line.partition("\t")
        _, tab, message = step_and_message.partition("\t")
        line = TIMESTAMP.sub("", COLOR.sub("", message if tab else raw_line)).rstrip()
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
