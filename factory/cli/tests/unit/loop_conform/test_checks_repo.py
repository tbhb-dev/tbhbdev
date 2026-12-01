# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
lazy from pathlib import Path

import pytest

from tbhbdev.loop_conform import checks_repo


def write(root: Path, name: str, content: str) -> None:
    path = root / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_k11_passes_when_no_scheduler_file_calls_the_loop(tmp_path: Path) -> None:
    write(tmp_path, "ops/backup.plist", "<string>/usr/bin/backup</string>\n")
    write(tmp_path, "docs/notes.md", "run mainloop by hand\n")
    assert checks_repo.k11(tmp_path, "mainloop").status == "PASS"


def test_k11_passes_for_a_repository_with_no_scheduler_file(tmp_path: Path) -> None:
    assert checks_repo.k11(tmp_path, "mainloop").status == "PASS"


@pytest.mark.parametrize(
    "name",
    [
        "ops/com.example.loop.plist",
        "ops/loop.service",
        "ops/loop.timer",
        "ops/loop.cron",
        "etc/cron.d/loop",
        "crontab",
    ],
)
def test_k11_fails_and_names_a_scheduler_file(tmp_path: Path, name: str) -> None:
    write(tmp_path, name, "*/5 * * * * /usr/bin/mainloop --once\n")
    result = checks_repo.k11(tmp_path, "mainloop")
    assert result.status == "FAIL"
    assert name in result.reason


def test_k11_ignores_the_git_directory(tmp_path: Path) -> None:
    write(tmp_path, ".git/hooks/loop.service", "mainloop\n")
    assert checks_repo.k11(tmp_path, "mainloop").status == "PASS"


def kit(root: Path, modes: list[str], fails: str, tests: list[str]) -> Path:
    ids = ", ".join(f'{{"id": "{mode}"}}' for mode in modes)
    write(root, "analysis/fmea.json", f'{{"failure_modes": [{ids}]}}\n')
    write(root, "tests/expected-fails.txt", fails)
    for name in tests:
        write(root, f"tests/{name}.sh", "exit 0\n")
    return root


def test_k22_passes_when_every_name_has_a_test(tmp_path: Path) -> None:
    root = kit(tmp_path, ["fm-stall", "fm-drift"], "# seeded\nweak-a\n\n", ["fm-stall"])
    write(root, "tests/fm-drift.py", "")
    write(root, "tests/weak-a.py", "")
    assert checks_repo.k22(root).status == "PASS"


def test_k22_fails_for_a_failure_mode_with_no_test(tmp_path: Path) -> None:
    root = kit(tmp_path, ["fm-stall", "fm-drift"], "", ["fm-stall"])
    result = checks_repo.k22(root)
    assert result.status == "FAIL"
    assert "fm-drift" in result.reason
    assert "fm-stall" not in result.reason


def test_k22_fails_for_a_seeded_weakness_with_no_test(tmp_path: Path) -> None:
    root = kit(tmp_path, ["fm-stall"], "weak-a\nweak-b\n", ["fm-stall", "weak-a"])
    result = checks_repo.k22(root)
    assert result.status == "FAIL"
    assert "weak-b" in result.reason
    assert "weak-a" not in result.reason


def test_k22_does_not_count_the_expected_fails_list_as_a_test(tmp_path: Path) -> None:
    root = kit(tmp_path, ["expected-fails"], "", [])
    assert checks_repo.k22(root).status == "FAIL"
