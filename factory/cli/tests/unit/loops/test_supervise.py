# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the supervisor with a fake process runner and wait."""

import json

from tbhbdev.loops import supervise
from tbhbdev.support.process import Outcome, Result

VERSION = ["tbhbdev", "--version"]
RESTART = ["systemctl", "restart", "loop.service"]


def result(*, ok: bool = True, out: str = "") -> Result:
    outcome = Outcome.OK if ok else Outcome.FAILED
    return Result(outcome, 0 if ok else 1, out.encode(), b"")


class Host:
    """A fake host: a queue of versions and restart outcomes."""

    def __init__(self, versions: list[Result], restarts: list[bool]) -> None:
        self.versions = iter(versions)
        self.restarts = iter(restarts)
        self.calls: list[list[str]] = []

    def execute(self, argv: list[str], _timeout: float) -> Result:
        self.calls.append(argv)
        if argv == VERSION:
            return next(self.versions)
        return result(ok=next(self.restarts))


def watch(host: Host, passes: int) -> list[dict[str, object]]:
    lines: list[str] = []
    remaining = iter(range(passes - 1))
    supervise.run(
        "loop.service",
        7,
        lambda _seconds: next(remaining, None) is None,
        host.execute,
        lines.append,
    )
    return [json.loads(line) for line in lines]


def test_a_changed_version_restarts_the_unit_once() -> None:
    host = Host([result(out="v1"), result(out="v2"), result(out="v2")], [True])

    lines = watch(host, 3)

    assert [line["action"] for line in lines] == ["none", "restarted", "none"]
    assert [line["version"] for line in lines] == ["v1", "v2", "v2"]
    assert host.calls.count(RESTART) == 1


def test_a_failed_restart_is_tried_again_on_the_next_pass() -> None:
    host = Host([result(out="v1"), result(out="v2"), result(out="v2")], [False, True])

    lines = watch(host, 3)

    assert [line["action"] for line in lines] == [
        "none",
        "restart-failed",
        "restarted",
    ]
    assert host.calls.count(RESTART) == 2


def test_an_unreadable_version_changes_nothing() -> None:
    host = Host(
        [result(out="v1"), result(ok=False), result(out=""), result(out="v1")], []
    )

    lines = watch(host, 4)

    assert [line["action"] for line in lines] == [
        "none",
        "unreadable",
        "unreadable",
        "none",
    ]
    assert lines[1]["version"] == "v1"
    assert RESTART not in host.calls
