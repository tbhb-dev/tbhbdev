lazy import pytest

from tbhbdev import cli


def test_issue_move_rejects_an_unqualified_address(
    capsys: pytest.CaptureFixture[str],
) -> None:
    argv = ["issue", "move", "7", "--repo", "o/other", "--dry-run"]

    assert cli.main(argv) == 64
    assert "qualified address" in capsys.readouterr().err
