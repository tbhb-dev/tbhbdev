"""Test the attributes a run's end record carries: fault type, role, contract."""

# gazelle:include_pytest_conftest false

from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.run_host import end_record, spike
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from pathlib import Path

    from tbhbdev.agent.run_host.state import Run


def _end(tmp_path: Path, rc: int, **changes: object) -> dict[str, str | bool | float]:
    run = make_run(tmp_path, **changes)
    return end_record.attributes(run, {"exit_code": rc, "ended": 1012.5})


def test_end_record_names_the_run_role_contract_and_archive(tmp_path: Path) -> None:
    attributes = _end(tmp_path, 0, role="ci_fix", expect_commit=True)
    run = make_run(tmp_path)
    assert attributes == {
        "event.name": "tbhb.run.end",
        "tbhb.run.role": "ci_fix",
        "tbhb.run.expects_commit": True,
        "tbhb.run.rc_class": "ok",
        "tbhb.run.duration": 12.5,
        "tbhb.archive.key": f"{run.host.name}/example",
    }


def test_end_record_role_falls_back_to_the_profile(tmp_path: Path) -> None:
    assert _end(tmp_path, 0)["tbhb.run.role"] == "build"


@pytest.mark.parametrize(
    ("rc", "expects_commit", "fault", "rc_class"),
    [
        (0, True, None, "ok"),
        (6, True, "run.no_commit", "publication"),
        (6, False, None, "publication"),
        (10, False, "review.verdict_missing", "publication"),
        (11, True, "author.pr_not_opened", "publication"),
        (143, False, "run.terminated", "terminated"),
        (1, False, None, "failed"),
    ],
)
def test_fault_type_follows_the_exit_code_and_the_contract(
    tmp_path: Path, rc: int, expects_commit: bool, fault: str | None, rc_class: str
) -> None:
    attributes = _end(tmp_path, rc, expect_commit=expects_commit)
    assert attributes.get("tbhb.fault.type") == fault
    assert attributes["tbhb.run.rc_class"] == rc_class


def _spike(tmp_path: Path, readme: str | None) -> tuple[Run, Path]:
    run = make_run(tmp_path, role="spike")
    workspace = tmp_path / "work"
    (workspace / spike.FOLDER).mkdir(parents=True)
    if readme is not None:
        (workspace / spike.FOLDER / "README.md").write_text(readme)
    return run, workspace


def test_a_spike_with_a_readme_is_moved_and_passes(tmp_path: Path) -> None:
    run, workspace = _spike(tmp_path, "result\n")
    report = run.files.path("report")
    assert spike.check(run, workspace, 0) == 0
    assert run.end_reason == (0, f"spike report in {report}")
    assert (report / "README.md").read_text() == "result\n"
    assert not (workspace / spike.FOLDER).exists()


@pytest.mark.parametrize("readme", [None, ""])
def test_a_spike_without_a_readme_fails_and_names_the_report_folder(
    tmp_path: Path, readme: str | None
) -> None:
    run, workspace = _spike(tmp_path, readme)
    report = run.files.path("report")
    assert spike.check(run, workspace, 0) == 1
    message = f"spike report missing: no README.md in {report}"
    assert run.end_reason == (1, message)
    assert message in run.files.path("log").read_text()


def test_a_failed_spike_keeps_its_exit_code_and_moves_its_report(
    tmp_path: Path,
) -> None:
    run, workspace = _spike(tmp_path, "partial\n")
    report = run.files.path("report")
    assert spike.check(run, workspace, 124) == 124
    assert run.end_reason == (
        124,
        f"spike failed with exit 124; report folder {report}",
    )
    assert (report / "README.md").read_text() == "partial\n"


def test_a_report_folder_that_is_a_link_is_not_moved(tmp_path: Path) -> None:
    run = make_run(tmp_path, role="spike")
    workspace = tmp_path / "work"
    workspace.mkdir()
    (tmp_path / "elsewhere").mkdir()
    (workspace / spike.FOLDER).symlink_to(tmp_path / "elsewhere")
    assert spike.check(run, workspace, 0) == 1
    assert not run.files.path("report").exists()
