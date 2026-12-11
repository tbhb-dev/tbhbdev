# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for the run log refusal line."""

from typing import TYPE_CHECKING

from tbhbdev.support import run_log

if TYPE_CHECKING:
    from pathlib import Path

    import pytest


def test_record_refusal_appends_the_first_line(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "run.log"
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(log))
    run_log.record_refusal("pr create", "first\nsecond")
    run_log.record_refusal("pre-push", "")
    assert log.read_text(encoding="utf-8") == (
        "refusal: pr create: first\nrefusal: pre-push: \n"
    )


def test_record_refusal_without_a_run_log_does_nothing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("TBHBDEV_RUN_LOG", raising=False)
    run_log.record_refusal("pr create", "refused")
    assert not list(tmp_path.glob("*.log"))


def test_record_refusal_ignores_an_unwritable_run_log(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_RUN_LOG", str(tmp_path))
    run_log.record_refusal("pr create", "refused")
