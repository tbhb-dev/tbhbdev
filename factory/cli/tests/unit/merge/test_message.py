# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Pure tests for merge message validation."""

import pytest

from tbhbdev.identity.commit.grammar import LINE
from tbhbdev.merge.message import (
    assemble,
    check_round_trip,
    check_subject,
    drop_opened,
    split_trailers,
)
from tbhbdev.pull_request.body import scan
from tbhbdev.pull_request.description import OPENED_LINE
from tbhbdev.testing.builders.merge_examples import ASSIST, GEN, OPENED


def test_a_trailer_git_cannot_read_back_fails() -> None:
    with pytest.raises(SystemExit, match="did not survive"):
        check_round_trip("other\n", [GEN])


def test_assembly_puts_trailers_after_the_rendered_sections() -> None:
    msg = assemble("fix: x (#7)", ["Why\nBecause."], [GEN, ASSIST])
    assert msg.text() == f"fix: x (#7)\n\nWhy\nBecause.\n\n{GEN}\n{ASSIST}\n"
    check_round_trip(f"{GEN}\n{ASSIST}\n", [GEN, ASSIST])


def test_opened_by_is_removed_from_the_final_trailer_block() -> None:
    lines, _ = scan(f"Why.\n\n{GEN}\n{OPENED}\n{ASSIST}\n".splitlines(), 1)
    rest, trailers = split_trailers(drop_opened(lines, LINE, OPENED_LINE), LINE)
    assert [line.text for line in rest] == ["Why.", ""]
    assert [(line.no, line.raw) for line in trailers] == [(3, GEN), (5, ASSIST)]


def test_subject_validation_uses_the_supplied_problems() -> None:
    with pytest.raises(SystemExit, match="too long; invalid type"):
        check_subject("bad", ["too long", "invalid type"])
