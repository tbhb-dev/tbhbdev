# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

from pathlib import Path

import pytest

from tbhbdev.loop_conform import checks_kit


@pytest.mark.parametrize(
    ("exit_code", "expected_status", "expected_reason"),
    [
        (0, "PASS", "kit check passed"),
        (3, "FAIL", "kit check exited 3"),
    ],
)
def test_k2_runs_script_for_relative_kit_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    exit_code: int,
    expected_status: str,
    expected_reason: str,
) -> None:
    kit_dir = tmp_path / "kit"
    script = kit_dir / "tools/check_all.sh"
    script.parent.mkdir(parents=True)
    script.write_text(f"touch marker.txt\nexit {exit_code}\n")
    monkeypatch.chdir(tmp_path)

    rel_kit = Path("kit")
    assert checks_kit.run_script(rel_kit / "tools/check_all.sh") == exit_code
    assert (kit_dir / "marker.txt").is_file()
    (kit_dir / "marker.txt").unlink()

    result = checks_kit.k2(rel_kit)
    assert result.status == expected_status
    assert expected_reason in result.reason
    assert (kit_dir / "marker.txt").is_file()


def test_run_script_returns_timed_out_code_when_script_exceeds_timeout(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "kit/tools/check_all.sh"
    script.parent.mkdir(parents=True)
    script.write_text("sleep 30\n")
    monkeypatch.setattr(checks_kit, "TIMEOUT_SECONDS", 0.2)

    assert checks_kit.run_script(script) == checks_kit.TIMED_OUT == 124


def test_k2_skips_when_script_times_out(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    kit_dir = tmp_path / "kit"
    script = kit_dir / "tools/check_all.sh"
    script.parent.mkdir(parents=True)
    script.write_text("sleep 30\n")
    monkeypatch.setattr(checks_kit, "TIMEOUT_SECONDS", 0.2)

    result = checks_kit.k2(kit_dir)

    assert result.status == "SKIP"
    assert result.reason == "kit check timed out"


def test_run_script_returns_not_found_code_when_bash_is_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    script = tmp_path / "kit/tools/check_all.sh"
    script.parent.mkdir(parents=True)
    script.write_text("exit 0\n")
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))

    assert checks_kit.run_script(script) == checks_kit.NOT_FOUND == 127
