"""The build event command writes one summary line."""

import json
from pathlib import Path

import pytest

from tbhbdev.bazel import command


def test_summary_excludes_option_values(capsys: pytest.CaptureFixture[str]) -> None:
    path = Path(__file__).with_name("testdata") / "pattern-file.jsonl"

    assert command.main([str(path)], "tbhbdev bazel") == 0

    out, err = capsys.readouterr()
    assert err == ""
    assert len(out.splitlines()) == 1
    assert "private-option-value" not in out
    summary = json.loads(out)
    assert summary["command"] == "test"
    assert summary["class"] == "affected"
    assert summary["patterns"] == ["//factory:small", "//factory:other"]


def test_usage_error_names_the_program(capsys: pytest.CaptureFixture[str]) -> None:
    with pytest.raises(SystemExit) as exit_info:
        command.main([], "tbhbdev bazel")

    assert exit_info.value.code == 2
    assert capsys.readouterr().err.startswith("usage: tbhbdev bazel ")
