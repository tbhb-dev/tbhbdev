"""Tests for reading CI failures for a fix brief."""

from tbhbdev.pull_request import ci_fix_failures

NEW = "b" * 40
OLD = "a" * 40


def test_failed_jobs_keep_newest_failed_attempt_in_name_order() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 20, "name": "prose", "conclusion": "cancelled", "head_sha": NEW},
        {"id": 19, "name": "prose", "conclusion": "failure", "head_sha": NEW},
        {"id": 18, "name": "coverage", "conclusion": "timed_out", "head_sha": NEW},
        {"id": 21, "name": "conclusion", "conclusion": "failure", "head_sha": NEW},
        {"id": 22, "name": "gazelle", "conclusion": "success", "head_sha": NEW},
        {"id": 23, "name": "gitleaks", "conclusion": None, "head_sha": NEW},
        {"id": 30, "name": "lint", "conclusion": "failure", "head_sha": OLD},
    ]

    assert ci_fix_failures.failed_jobs(check_runs, NEW) == [
        (18, "coverage", "timed_out"),
        (20, "prose", "cancelled"),
    ]


def test_triage_quotes_only_the_failing_job_at_the_current_head() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 5, "name": "lint", "conclusion": "failure", "head_sha": OLD},
        {"id": 9, "name": "ruff-format", "conclusion": "failure", "head_sha": NEW},
    ]
    logs = {5: "lint\trun\tERROR: lint rule E501", 9: "ruff-format\tformat\tFAIL: x"}

    triage = ci_fix_failures.triage(check_runs, NEW, logs, 0)

    assert triage == ci_fix_failures.Triage(
        "fix", "check run 9, job ruff-format: FAIL: x"
    )
    assert ci_fix_failures.triage(check_runs[:1], NEW, logs, 0) is None


def test_triage_reruns_a_set_up_http_error_twice_then_escalates() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "ruff-format", "conclusion": "failure", "head_sha": NEW},
    ]
    log = "ruff-format\tSet up job\t2026-11-28T07:06:05Z ERROR: HTTP 500 on download"
    expected = "check run 9, job ruff-format: ERROR: HTTP 500 on download"

    for reruns, action in ((0, "rerun"), (1, "rerun"), (2, "escalate")):
        assert ci_fix_failures.triage(check_runs, NEW, {9: log}, reruns) == (
            ci_fix_failures.Triage(action, expected)
        )


TRANSIENT_LINES = [
    "checksum mismatch for the downloaded archive",
    "uv sync timed out on all 3 attempts (150 s each).",
    "request returned status code 618",
    "stream error: INTERNAL_ERROR",
    "unexpected header in the response",
    "Failed to download the toolchain",
    (
        "E: Failed to fetch http://archive.ubuntu.com/ubuntu/dists/noble/InRelease  "
        "Could not connect to archive.ubuntu.com:80, connection timed out"
    ),
    "E: Unable to fetch some archives, maybe run apt-get update?",
    '<?xml version="1.0"?><Error>',
]


def test_triage_reruns_each_transient_fault_then_escalates() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "tests", "conclusion": "failure", "head_sha": NEW},
    ]
    last_rerun = ci_fix_failures.MAX_RERUNS - 1

    for line in TRANSIENT_LINES:
        log = f"tests\tRun tests\t2026-11-28T07:06:05Z {line}"
        expected = f"check run 9, job tests: {line}"
        for reruns, action in (
            (0, "rerun"),
            (last_rerun, "rerun"),
            (ci_fix_failures.MAX_RERUNS, "escalate"),
        ):
            assert ci_fix_failures.triage(check_runs, NEW, {9: log}, reruns) == (
                ci_fix_failures.Triage(action, expected)
            ), (line, reruns)


def test_triage_fixes_an_assertion_failure_with_no_transient_fault() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "tests", "conclusion": "failure", "head_sha": NEW},
    ]
    log = "tests\tRun tests\tassert 1 == 2"

    triage = ci_fix_failures.triage(check_runs, NEW, {9: log}, 0)

    assert triage == ci_fix_failures.Triage(
        "fix", "check run 9, job tests: assert 1 == 2"
    )


def test_triage_fixes_a_permanent_uv_sync_failure() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "tests", "conclusion": "failure", "head_sha": NEW},
    ]
    line = (
        "rules_python_env: uv sync failed (1): error: "
        "the interpreter 3.9 does not satisfy requires-python >=3.12"
    )
    log = f"tests\tRun tests\t2026-11-28T07:06:05Z {line}"

    triage = ci_fix_failures.triage(check_runs, NEW, {9: log}, 0)

    assert triage == ci_fix_failures.Triage("fix", f"check run 9, job tests: {line}")


def test_triage_fixes_an_http_error_outside_the_set_up_step() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "tests", "conclusion": "failure", "head_sha": NEW},
    ]
    log = "tests\tRun tests\tERROR: HTTP 500 from the service under test"

    triage = ci_fix_failures.triage(check_runs, NEW, {9: log}, 0)

    assert triage is not None
    assert triage.action == "fix"


def test_newest_size_job_includes_successful_attempts() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 12, "name": "pr-size", "conclusion": "success", "head_sha": NEW},
        {"id": 11, "name": "pr-size", "conclusion": "failure", "head_sha": NEW},
        {"id": 13, "name": "prose", "conclusion": "failure", "head_sha": NEW},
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


def test_triage_cancelled_job_reports_step_duration_limit_and_progress() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "bazel (macos)", "conclusion": "cancelled", "head_sha": NEW},
    ]
    lines = [
        "bazel (macos)\tCheckout\t2026-11-28T07:00:00Z Checking out HEAD",
        "bazel (macos)\tTest\t2026-11-28T07:01:00.0000000Z [1/12] Compiling a",
        *[
            (
                f"bazel (macos)\tTest\t2026-11-28T07:{minute:02d}:00.0000000Z "
                f"[{index}/12] Compiling step {index}"
            )
            for index, minute in enumerate(range(3, 28, 3), start=2)
        ],
        "bazel (macos)\tTest\t2026-11-28T07:29:00.0000000Z [11/12] Compiling k",
        "bazel (macos)\tTest\t2026-11-28T07:30:15.0000000Z [12/12] Linking target",
        "bazel (macos)\tComplete job\t2026-11-28T07:30:16.0000000Z Cleaning up",
    ]
    log = "\n".join(lines)

    triage = ci_fix_failures.triage(check_runs, NEW, {9: log}, 0)

    assert triage == ci_fix_failures.Triage(
        "fix",
        "\n".join(
            [
                (
                    "check run 9, job bazel (macos): job cancelled by timeout "
                    "(step Test, duration 29m 15s, limit 30m)"
                ),
                *[f"[{index}/12] Compiling step {index}" for index in range(3, 11)],
                "[11/12] Compiling k",
                "[12/12] Linking target",
            ]
        ),
    )


def test_triage_cancelled_job_handles_empty_log_and_unknown_limit() -> None:
    check_runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "custom-job", "conclusion": "cancelled", "head_sha": NEW},
    ]

    triage = ci_fix_failures.triage(check_runs, NEW, {9: ""}, 0)

    assert triage == ci_fix_failures.Triage(
        "fix",
        (
            "check run 9, job custom-job: job cancelled "
            "(step unknown, duration unknown, limit unknown)"
        ),
    )


def test_triage_cancelled_job_handles_cleanup_only_and_short_durations() -> None:
    cleanup_log = "\ngazelle\tPost Checkout\t\ngazelle\tComplete job\tCleaning up"
    short_log = (
        "gazelle\tRun\t2026-11-28T07:00:00Z start\n"
        "gazelle\tRun\t2026-11-28T07:00:45Z TLS handshake timeout"
    )
    under_threshold_log = (
        "gazelle\tRun\t2026-11-28T07:00:00.5000000Z start\n"
        "gazelle\tRun\t2026-11-28T07:13:00.0000000Z end"
    )
    runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "gazelle", "conclusion": "cancelled", "head_sha": NEW},
    ]

    assert ci_fix_failures.triage(
        runs, NEW, {9: cleanup_log}, 0
    ) == ci_fix_failures.Triage(
        "fix",
        (
            "check run 9, job gazelle: job cancelled "
            "(step Complete job, duration unknown, limit 15m)\n"
            "Cleaning up"
        ),
    )
    assert ci_fix_failures.triage(
        runs, NEW, {9: short_log}, 0
    ) == ci_fix_failures.Triage(
        "fix",
        (
            "check run 9, job gazelle: job cancelled "
            "(step Run, duration 45s, limit 15m)\n"
            "start\nTLS handshake timeout"
        ),
    )
    assert ci_fix_failures.triage(
        runs, NEW, {9: under_threshold_log}, 0
    ) == ci_fix_failures.Triage(
        "fix",
        (
            "check run 9, job gazelle: job cancelled "
            "(step Run, duration 12m 59s, limit 15m)\n"
            "start\nend"
        ),
    )


def test_triage_uses_affected_targets_limit_and_full_job_duration() -> None:
    runs: list[ci_fix_failures.CheckRun] = [
        {
            "id": 9,
            "name": "affected-targets",
            "conclusion": "cancelled",
            "head_sha": NEW,
        },
    ]
    log = (
        "affected-targets\tCheckout\t2026-11-28T07:00:20Z Checking out HEAD\n"
        "affected-targets\tCheckout\t2026-11-28T07:00:00Z Starting checkout\n"
        "affected-targets\tSelect targets\t2026-11-28T07:26:00Z start\n"
        "affected-targets\tSelect targets\t2026-11-28T07:27:00Z end\n"
        "affected-targets\tComplete job\t2026-11-28T07:28:00Z Cleaning up\n"
        "affected-targets\tComplete job\t2026-11-28T07:27:59Z Finishing"
    )

    assert ci_fix_failures.triage(runs, NEW, {9: log}, 0) == ci_fix_failures.Triage(
        "fix",
        (
            "check run 9, job affected-targets: job cancelled by timeout "
            "(step Select targets, duration 1m, limit 30m)\nstart\nend"
        ),
    )


def test_triage_cancelled_job_reports_explicit_timeout_with_unknown_limit() -> None:
    runs: list[ci_fix_failures.CheckRun] = [
        {"id": 9, "name": "custom-job", "conclusion": "cancelled", "head_sha": NEW},
    ]

    for message in (
        "The action has timed out.",
        "The operation was canceled because it exceeded the time limit.",
    ):
        log = f"custom-job\tComplete job\t##[error]{message}"
        assert ci_fix_failures.triage(runs, NEW, {9: log}, 0) == ci_fix_failures.Triage(
            "fix",
            (
                "check run 9, job custom-job: job cancelled by timeout "
                "(step Complete job, duration unknown, limit unknown)\n"
                f"##[error]{message}"
            ),
        )
