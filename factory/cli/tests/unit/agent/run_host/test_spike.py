"""A spike passes only with a README.md in its report folder."""

# gazelle:include_pytest_conftest false

from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent.run_host import spike
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from pathlib import Path


def test_a_report_with_a_readme_passes_and_the_terminal_record_names_the_folder(
    tmp_path: Path,
) -> None:
    run = make_run(tmp_path, role="spike")
    report = run.files.path("report")
    report.mkdir()
    (report / "README.md").write_text("result\n")
    assert spike.check(run, 0) == 0
    assert run.end_reason == (0, f"spike report in {report}")


@pytest.mark.parametrize("readme", [None, ""])
def test_a_missing_or_empty_readme_fails_and_names_the_folder(
    tmp_path: Path, readme: str | None
) -> None:
    run = make_run(tmp_path, role="spike")
    report = run.files.path("report")
    report.mkdir()
    if readme is not None:
        (report / "README.md").write_text(readme)
    assert spike.check(run, 0) == 1
    message = f"spike report missing: no README.md in {report}"
    assert run.end_reason == (1, message)
    assert message in run.files.path("log").read_text()


def test_a_failed_run_keeps_its_exit_code(tmp_path: Path) -> None:
    run = make_run(tmp_path, role="spike")
    assert spike.check(run, 124) == 124
    assert run.end_reason is None
