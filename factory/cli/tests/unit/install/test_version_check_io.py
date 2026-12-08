# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

from typing import TYPE_CHECKING

from tbhbdev.install import version_check

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_run_returns_status_and_stdout() -> None:
    assert version_check.run(["sh", "-c", "echo out; exit 4"]) == (4, "out\n")


def test_run_reports_255_when_the_program_is_missing() -> None:
    assert version_check.run(["/nonexistent/tbhbdev-probe"]) == (255, "")


def test_run_reports_255_when_the_program_is_not_executable(tmp_path: Path) -> None:
    script = tmp_path / "probe"
    script.write_text("#!/bin/sh\n")
    assert version_check.run([str(script)]) == (255, "")


def test_run_reports_255_when_the_program_times_out(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(version_check, "TIMEOUT", 0.2)
    assert version_check.run(["sleep", "30"]) == (255, "")
