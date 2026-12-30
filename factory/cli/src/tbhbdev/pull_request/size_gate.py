"""PR size counts and sizing verdicts."""

import json
import os
import sys
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, cast

from tbhbdev.pull_request import repository as pr_repository
from tbhbdev.pull_request import tools as pr_tools
from tbhbdev.support import process

if TYPE_CHECKING:
    from collections.abc import Callable

DATA = Path(__file__).with_name("size_gate_data")
COUNT_KEYS = ("code_lines", "code_limit", "raw_lines", "raw_limit")
SIZE_REVIEW = "size-review"
COUNTER_TIMEOUT = 60
EXEMPT = "PR_SIZE_EXEMPT"


@dataclass(frozen=True)
class SizeCounts:
    code_lines: int
    code_limit: int
    raw_lines: int
    raw_limit: int
    failed: str | None
    imported_lines: int | None = None
    branch_exempt: bool = False
    note: str = ""
    """What PR_SIZE_EXEMPT did to the count, for the user."""


class SizeCountError(Exception):
    """The counter could not run or returned an invalid result."""


def print_counts(command: str, counts: SizeCounts, branch: str) -> None:
    """Print size totals for check, imports and exempt branches."""
    output = sys.stdout if command == "check" else sys.stderr
    if counts.imported_lines is not None:
        print(
            f"{counts.imported_lines} added lines verified by import maps", file=output
        )
    if command == "check" or counts.imported_lines is not None or counts.branch_exempt:
        print(f"{counts.code_lines} code lines, limit {counts.code_limit}", file=output)
        print(f"{counts.raw_lines} raw lines, limit {counts.raw_limit}", file=output)
    if counts.branch_exempt:
        print(
            f"Branch {branch} is exempt from the size limit by "
            ".github/pr-size-exempt-branches.txt",
            file=output,
        )
    if counts.note:
        print(counts.note, file=output)


def size_counts(  # noqa: PLR0913 -- refs, branch name and counter tools are independent inputs.
    base: str,
    head: str,
    *,
    default_ref: str | None = None,
    head_branch: str = "",
    scc: str = "scc",
    git: str = "git",
    env: dict[str, str] | None = None,
) -> SizeCounts:
    """Count added lines, excluding shared default-branch changes if given.

    Raises:
        SizeCountError: The command is unavailable, fails or returns bad JSON.
    """
    try:
        done = process.run(
            [
                "bash",
                str(DATA / "pr-size.sh"),
                base,
                head,
                scc,
                git,
                str(DATA / "pr-size-exempt.txt"),
                default_ref or "",
                sys.executable,
                head_branch,
            ],
            timeout=COUNTER_TIMEOUT,
            options=None if env is None else process.Options(env=env),
        )
    except OSError as exc:
        raise SizeCountError(str(exc)) from exc
    if done.outcome is process.Outcome.TIMED_OUT:
        message = f"counter did not finish within {COUNTER_TIMEOUT} seconds"
        raise SizeCountError(message)
    if done.outcome is process.Outcome.MISSING:
        message = "counter needs bash, which was not found"
        raise SizeCountError(message)
    if done.returncode:
        message = done.stderr.decode(errors="replace").strip() or (
            f"counter exited {done.returncode}"
        )
        raise SizeCountError(message)
    try:
        data: object = json.loads(done.stdout)
    except ValueError as exc:
        message = "counter returned invalid JSON"
        raise SizeCountError(message) from exc
    if (
        not isinstance(data, dict)
        or any(type(data.get(key)) is not int for key in COUNT_KEYS)
        or type(data.get("branch_exempt")) is not bool
        or "imported_lines" not in data
        or (
            data["imported_lines"] is not None
            and type(data["imported_lines"]) is not int
        )
        or "failed" not in data
        or cast(
            "object",  # pragma: no mutate -- Type-only argument.
            data["failed"],
        )
        not in ("code", "raw", None)
    ):
        message = "counter returned invalid size counts"
        raise SizeCountError(message)
    return SizeCounts(
        *(
            cast(
                "int",  # pragma: no mutate -- Type-only argument.
                data[key],
            )
            for key in COUNT_KEYS
        ),
        failed=cast(
            "str | None",  # pragma: no mutate -- Type-only argument.
            data["failed"],
        ),
        imported_lines=data["imported_lines"],
        branch_exempt=data["branch_exempt"],
    )


def repository_variable(repo: str | None = None) -> tuple[str, str]:
    """The Actions variable PR_SIZE_EXEMPT of REPO, or why not.

    Without REPO it reads the repository of origin.
    """
    try:
        repo = repo or pr_repository.origin_repository(allow_push_fallback=True)
        done = pr_tools.gh(["variable", "get", EXEMPT, "--repo", repo])
    except SystemExit as exc:
        return "", str(exc)
    if done.returncode != 0:
        return "", " ".join(done.stderr.split()) or f"gh exited {done.returncode}"
    return done.stdout.removesuffix("\n"), ""


def counts_with_variable(
    count: Callable[..., SizeCounts], *, ask: bool = True
) -> SizeCounts:
    """Count, and over the limit count again with the repository's exemptions.

    COUNT is ``size_counts`` with its arguments bound. The counter reads
    PR_SIZE_EXEMPT from the environment, so GitHub is asked only without it.
    """
    counts = count()
    value = os.environ.get(EXEMPT)
    if value is None:
        if counts.failed is None or not ask:
            return counts
        value, why = repository_variable()
        if why:
            return replace(counts, note=f"no exemption from {EXEMPT}: {why}")
        counts = count(env={**os.environ, EXEMPT: value})
    if value:
        note = f"{EXEMPT} exempts {value} from the size limit"
        return replace(counts, note=note)
    return counts


def size_verdict(line: str, head: str) -> str | None:
    """Return the sizing verdict from a final line that names the pinned head."""
    if line == f"VERDICT: SPLIT {head}":
        return "SPLIT"
    if line == f"VERDICT: OVERRIDE {head}":
        return "OVERRIDE"
    return None
