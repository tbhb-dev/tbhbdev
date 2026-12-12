# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the heartbeat loop with a fake wait."""

import json

from tbhbdev.loops import heartbeat


def test_one_line_per_pass_until_the_wait_says_stop() -> None:
    lines: list[str] = []
    waits: list[float] = []
    answers = iter([False, False, True])

    def wait(seconds: float) -> bool:
        waits.append(seconds)
        return next(answers)

    count = heartbeat.run(5, wait, lines.append)

    assert count == 3
    assert waits == [5, 5, 5]
    records = [json.loads(line) for line in lines]
    assert [record["pass"] for record in records] == [1, 2, 3]
    assert {record["loop"] for record in records} == {"heartbeat"}
    assert all(record["at"] for record in records)


def test_a_stop_during_the_first_wait_still_logs_that_pass() -> None:
    lines: list[str] = []

    assert heartbeat.run(1, lambda _seconds: True, lines.append) == 1
    assert len(lines) == 1
