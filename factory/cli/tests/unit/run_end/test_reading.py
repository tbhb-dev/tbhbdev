"""Exercise the run end readers with recorded text and fixed times."""

from datetime import UTC, datetime

import pytest

from tbhbdev.run_end import reading as run_end


@pytest.mark.parametrize(
    ("name", "repo", "pr", "tied"),
    [
        ("tbhbdev-224-loop-r1-dd4e", "tbhbdev", 224, True),
        ("tbhbdev-ci-fix-failures-8e81", None, None, False),
        ("tbhbdev-pr-loop-merge-queue-c2bb", None, None, False),
        ("my_repo.v2-224-loop-r1-dd4e", "my_repo.v2", 224, False),
        ("my-repo-224-fix", None, None, True),
    ],
)
def test_read_run_name(
    name: str, repo: str | None, pr: int | None, *, tied: bool
) -> None:
    run = run_end.read_run_name(name)
    assert (run.repo, run.pr, run.tied) == (repo, pr, tied)


@pytest.mark.parametrize(
    ("line", "phase", "rc", "ended"),
    [
        ("phase=ended exit_code=0", "ended", "0", True),
        ("phase=ended rc=0", "ended", "0", True),
        ("phase=ended rc=1 exit_code=0", "ended", "0", True),
        ("phase=ended exit_code=1 elapsed=12", "ended", "1", True),
        ("phase=running", "running", None, False),
        ("phase=ended_extra other_rc=1", "ended_extra", None, False),
    ],
)
def test_read_status(line: str, phase: str, rc: str | None, *, ended: bool) -> None:
    status = run_end.read_status(line)
    assert (status.phase, status.exit_code, status.ended) == (phase, rc, ended)


@pytest.mark.parametrize(
    ("harness", "text", "group"),
    [
        ("claude", "You've hit your weekly limit", "sonnet"),
        ("claude", "You've HIT YOUR WEEKLY LIMIT", "sonnet"),
        ("codex", "You've hit your weekly limit", None),
        ("claude", "The run ended", None),
    ],
)
def test_limit_message(harness: str, text: str, group: str | None) -> None:
    assert run_end.limit_message(harness, text) == group


@pytest.mark.parametrize(
    ("text", "now", "reset"),
    [
        ("resets 3am (UTC)", (2026, 12, 1, 2, 0), (2026, 12, 1, 3, 0)),
        ("resets 3am (UTC)", (2026, 12, 1, 4, 0), (2026, 12, 2, 3, 0)),
        (
            "resets Dec 2, 3:30pm (America/New_York)",
            (2026, 12, 1, 4, 0),
            (2026, 12, 2, 20, 30),
        ),
        (
            "resets Dec 2, 3:30pm (America/New_York)",
            (2026, 12, 3, 4, 0),
            (2027, 12, 2, 20, 30),
        ),
    ],
)
def test_limit_until(text: str, now: tuple[int, ...], reset: tuple[int, ...]) -> None:
    now_at = datetime(*now, tzinfo=UTC).timestamp()
    assert run_end.limit_until(text, now_at) == datetime(*reset, tzinfo=UTC).timestamp()


@pytest.mark.parametrize("text", ["No reset time", "resets 3am (Unknown/Zone)"])
def test_limit_until_fallback(text: str) -> None:
    now = datetime(2026, 12, 1, tzinfo=UTC).timestamp()
    assert run_end.limit_until(text, now) == now + 18000


def test_fix_run_retries_once_per_head_then_wakes_coord() -> None:
    status = run_end.read_status("phase=ended exit_code=9")
    relaunched: frozenset[str] = frozenset()
    assert run_end.relaunch_fix(status, "3cfce950", relaunched)
    relaunched |= {"3cfce950"}
    assert not run_end.relaunch_fix(status, "3cfce950", relaunched)
    assert run_end.relaunch_fix(status, "a1b2c3d4", relaunched)


@pytest.mark.parametrize("line", ["phase=ended exit_code=0", "phase=ended exit_code=1"])
def test_fix_run_with_another_exit_code_is_not_relaunched(line: str) -> None:
    assert not run_end.relaunch_fix(run_end.read_status(line), "3cfce950", frozenset())
