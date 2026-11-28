"""Tests for reading CI failures for a fix brief."""

from tbhbdev.alpha import ci_fix_failures


def test_failed_jobs_keep_newest_failed_attempt_in_name_order() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 20, "name": "prose", "conclusion": "cancelled"},
        {"id": 19, "name": "prose", "conclusion": "failure"},
        {"id": 18, "name": "branch coverage", "conclusion": "timed_out"},
        {"id": 21, "name": "conclusion", "conclusion": "failure"},
        {"id": 22, "name": "gazelle", "conclusion": "success"},
        {"id": 23, "name": "gitleaks", "conclusion": None},
    ]

    assert ci_fix_failures.failed_jobs(check_runs) == [
        (18, "branch coverage", "timed_out"),
        (20, "prose", "cancelled"),
    ]


def test_newest_size_job_includes_successful_attempts() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 12, "name": "pr-size", "conclusion": "success"},
        {"id": 11, "name": "pr-size", "conclusion": "failure"},
        {"id": 13, "name": "prose", "conclusion": "failure"},
    ]

    assert ci_fix_failures.newest_size_job(check_runs) == 12
    assert ci_fix_failures.newest_size_job(check_runs[2:]) == 0


def test_log_lines_clean_and_filter_output() -> None:
    log = (
        "job\tstep\t\x1b[0;31m2026-11-28T07:06:05.432Z FAIL //cli:test\x1b[0m  \n"
        "job\tstep\t##[error]2026-11-28T07:06:06Z ^[[31mERROR: assertion^[[m\n"
        "2026-11-28T07:06:07Z   42 | expected = 1 \n"
        "FAIL\tkept without a second tab  \n"
        "job\tstep\tfinished\n"
    )

    assert ci_fix_failures.log_lines(log) == [
        "FAIL //cli:test",
        "ERROR: assertion",
        "  42 | expected = 1",
        "FAIL\tkept without a second tab",
    ]


def test_log_lines_limit_length_and_keep_both_ends() -> None:
    lines = [f"ERROR: {number} " + "x" * 260 for number in range(60)]
    clipped = [line[:260] for line in lines]

    assert ci_fix_failures.log_lines("\n".join(lines[:50])) == clipped[:50]
    assert ci_fix_failures.log_lines("\n".join(lines)) == [
        *clipped[:20],
        "... (10 more matching lines) ...",
        *clipped[-30:],
    ]


def test_infrastructure_cause_returns_first_matching_line() -> None:
    assertion = "AssertionError: expected 42"
    unavailable = "ERROR: HTTP 503 while downloading"
    lines = [assertion, unavailable, "TLS handshake timeout"]

    assert ci_fix_failures.infrastructure_cause([assertion]) is None
    assert ci_fix_failures.infrastructure_cause(lines) == unavailable


def test_local_command_matches_ci_job_names() -> None:
    commands = {
        "bazel (shard 1)": "`bazelisk test <the //... labels on the FAIL lines>`",
        "factory/cli branch coverage": (
            "`bazelisk run //:preflight -- --check cli-coverage origin/main`"
        ),
        "gazelle-current": "`bazelisk run //:gazelle`, then commit the diff it leaves",
        "pr-size": (
            "`bazelisk run //:preflight -- --check pr-size origin/main` "
            "(make the change smaller; never raise the limit)"
        ),
        "prose": "`bazelisk run //:preflight -- --check prose origin/main`",
        "gitleaks": (
            "`bazelisk run //:preflight -- --check gitleaks-history origin/main`"
        ),
        "design-report": (
            "`bazelisk run //:preflight -- --check design-report origin/main`"
        ),
        "agent-capacity image and vulnerability scans": (
            "`bazelisk run //:preflight -- --check agent-capacity-images origin/main` "
            "or `--check agent-capacity-vulnerabilities`, whichever step failed"
        ),
    }

    for name, command in commands.items():
        assert ci_fix_failures.local_command(name) == command
    assert (
        ci_fix_failures.local_command("bazel (shard 1) branch coverage")
        == commands["bazel (shard 1)"]
    )
    assert ci_fix_failures.local_command("actionlint") is None
