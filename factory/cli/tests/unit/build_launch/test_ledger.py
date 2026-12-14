"""Test selecting an arm before a launch records it."""

import pytest

from tbhbdev.build_launch import ledger


@pytest.mark.parametrize(
    ("key", "expected"),
    [("o/r#1", "codex"), ("o/r#2", "sonnet"), ("o/r#4", "hydrogen")],
)
def test_assign_prints_the_arm_before_launch(
    key: str, expected: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert ledger.main(["assign", key], "build-ledger") == 0
    assert capsys.readouterr().out == expected + "\n"
