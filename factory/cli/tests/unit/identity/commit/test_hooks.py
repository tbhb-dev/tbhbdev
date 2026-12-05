# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Test the subject check for run commits."""

lazy from pathlib import Path

import pytest

from tbhbdev.identity.commit import hooks


@pytest.mark.parametrize(
    ("suffix", "error"),
    [("", ""), (".", "subject is 73 characters; the limit is 72\n")],
)
def test_run_commit_subject(
    suffix: str,
    error: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.chdir(Path(__file__).resolve().parents[6])
    message = tmp_path / "COMMIT_EDITMSG"
    message.write_text(
        "fix(cli): reject subjects that are too long when a run makes "
        f"its commits{suffix}\n"
        "\nGenerated-by: LLM harness=codex;model=openai:test\n",
        encoding="utf-8",
    )

    assert hooks.cmd_check(str(message), {hooks.RUN_HOOK_ENV: "1"}) == int(bool(error))
    assert capsys.readouterr().err == error
