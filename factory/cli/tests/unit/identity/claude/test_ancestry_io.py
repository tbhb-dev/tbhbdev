# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for identity claude ancestry."""

import os
import subprocess
lazy from collections.abc import Callable, Mapping

import pytest

from tbhbdev.identity.claude import ancestry as claude_ancestry


def ps_command(pid: int) -> str:
    """What ps reports for a process; skips the test where a sandbox denies ps."""
    try:
        done = subprocess.run(
            ["ps", "-ww", "-o", "command=", "-p", str(pid)],
            capture_output=True,
            text=True,
            check=True,
        )
    except PermissionError:
        pytest.skip("this sandbox denies ps")
    return done.stdout.strip()


def test_ancestry_reads_real_processes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(claude_ancestry, "ANCESTRY_LIMIT", 1)
    rows = claude_ancestry.ancestry()
    # pytest-xdist retitles its workers ("[pytest-xdist running] ..."), so
    # check the command against what ps itself reports rather than "python".
    assert rows == [ps_command(os.getpid())]
    monkeypatch.setattr(os, "getpid", lambda: 999999999)
    assert claude_ancestry.ancestry() == []


def fake_ps(
    monkeypatch: pytest.MonkeyPatch, rows: dict[str, tuple[str, str]], start: int
) -> None:
    monkeypatch.setattr(claude_ancestry, "process_row", rows.get)
    monkeypatch.setattr(os, "getpid", lambda: start)


def test_ancestry_walks_up_to_claude(monkeypatch: pytest.MonkeyPatch) -> None:
    rows = {
        "10": ("20", "/bin/zsh -c eval a"),
        "20": ("30", "node tool"),
        "30": ("40", "/usr/local/bin/claude --flag"),
        "40": ("1", "login"),
    }
    fake_ps(monkeypatch, rows, 10)
    assert claude_ancestry.ancestry() == [
        "/bin/zsh -c eval a",
        "node tool",
        "/usr/local/bin/claude --flag",
    ]
    fake_ps(monkeypatch, rows, 30)
    assert claude_ancestry.ancestry() == ["/usr/local/bin/claude --flag"]


@pytest.mark.parametrize(
    ("start", "expected"),
    [(10, ["a", "b"]), (30, ["c"]), (40, ["d"]), (70, ["g"])],
)
def test_ancestry_stops_at_init_and_gaps(
    monkeypatch: pytest.MonkeyPatch, start: int, expected: list[str]
) -> None:
    rows = {
        "10": ("20", "a"),
        "20": ("1", "b"),
        "30": ("0", "c"),
        "40": ("", "d"),
        "70": ("999", "g"),
        "": ("999", "after-empty"),
        "0": ("999", "after-zero"),
        "1": ("999", "after-one"),
    }
    fake_ps(monkeypatch, rows, start)
    assert claude_ancestry.ancestry() == expected


def test_ancestry_stops_at_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    fake_ps(monkeypatch, {"50": ("60", "e"), "60": ("50", "f")}, 50)
    assert len(claude_ancestry.ancestry()) == claude_ancestry.ANCESTRY_LIMIT
    monkeypatch.setattr(claude_ancestry, "ANCESTRY_LIMIT", 3)
    assert claude_ancestry.ancestry() == ["e", "f", "e"]


def test_ancestry_starts_at_this_process() -> None:
    # Compared with ps, not a "python" substring: xdist workers retitle themselves.
    chain = claude_ancestry.ancestry()
    assert chain[:2] == [ps_command(os.getpid()), ps_command(os.getppid())]


@pytest.mark.parametrize(
    ("start", "expected"), [(10, ["/bin/claude --a b"]), (20, ["claude"])]
)
def test_ancestry_recognizes_claude_by_its_first_word(
    monkeypatch: pytest.MonkeyPatch, start: int, expected: list[str]
) -> None:
    rows = {
        "10": ("20", "/bin/claude --a b"),
        "20": ("30", "claude"),
        "30": ("1", "login"),
    }
    fake_ps(monkeypatch, rows, start)
    assert claude_ancestry.ancestry() == expected


EXEC_ROWS = {
    "10": ("20", "/x/bin/python /x/bin/tbhbdev pr create"),
    "20": ("30", "/bin/bash /x/push-line.sh /x/list"),
    "30": ("40", "/usr/local/bin/claude --flag"),
}
TASKS = "/private/tmp/claude-501/-p/s/tasks"


def open_files(
    files: Mapping[tuple[str, int], str | None],
) -> Callable[[str, int], str | None]:
    def fd_path(pid: str, fd: int) -> str | None:
        return files.get((pid, fd))

    return fd_path


@pytest.mark.parametrize(
    ("stdout", "stderr", "expected"),
    [
        (f"{TASKS}/b1.output", f"{TASKS}/b1.output", ["b1"]),
        (None, f"{TASKS}/b2.output", ["b2"]),
        (f"{TASKS}/b3.output", f"{TASKS}/b1.output", ["b1", "b3"]),
        ("/x/logs/b1.output", f"{TASKS}/b1.log", []),
        ("pipe:[7]", None, []),
    ],
)
def test_task_ids_read_the_output_files_of_the_command_claude_started(
    monkeypatch: pytest.MonkeyPatch,
    stdout: str | None,
    stderr: str | None,
    expected: list[str],
) -> None:
    fake_ps(monkeypatch, EXEC_ROWS, 10)
    files = {
        ("20", 1): stdout,
        ("20", 2): stderr,
        ("10", 1): f"{TASKS}/b9.output",
        ("30", 1): f"{TASKS}/b8.output",
    }
    monkeypatch.setattr(claude_ancestry, "fd_path", open_files(files))
    assert claude_ancestry.task_ids() == expected


@pytest.mark.parametrize(
    "rows",
    [
        {"10": ("20", "a"), "20": ("1", "/bin/bash /x/push-line.sh")},
        {"10": ("40", "/usr/local/bin/claude --flag")},
    ],
)
def test_task_ids_need_a_command_that_claude_started(
    monkeypatch: pytest.MonkeyPatch, rows: dict[str, tuple[str, str]]
) -> None:
    fake_ps(monkeypatch, rows, 10)
    every = {(pid, fd): f"{TASKS}/b1.output" for pid in rows for fd in (1, 2)}
    monkeypatch.setattr(claude_ancestry, "fd_path", open_files(every))
    assert claude_ancestry.task_ids() == []
