"""The build event command writes one summary line."""

import json
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.bazel import command

if TYPE_CHECKING:
    import pytest


def test_summary_excludes_option_values(capsys: pytest.CaptureFixture[str]) -> None:
    path = Path(__file__).with_name("testdata") / "pattern-file.jsonl"

    assert command.main([str(path)]) == 0

    out, err = capsys.readouterr()
    assert err == ""
    assert len(out.splitlines()) == 1
    assert "private-option-value" not in out
    summary = json.loads(out)
    assert summary["command"] == "test"
    assert summary["class"] == "affected"
    assert summary["patterns"] == ["//factory:small", "//factory:other"]
