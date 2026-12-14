import sys
from pathlib import Path
from typing import cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cli
from tbhbdev.content import vet
from tbhbdev.pull_request.frontmatter import parse_frontmatter
lazy from tbhbdev.support.json import JSON

DECISIONS = (
    Path(__file__).resolve().parents[2] / "src/tbhbdev/pm/schemas/testdata/decision"
)


@pytest.mark.parametrize(
    ("name", "refused_path"),
    [
        ("options", None),
        ("options-six", None),
        ("rendered", None),
        ("options-one", "blocks.options.metrics.listItems"),
        ("authority-missing", "metadata.fields.authority"),
    ],
)
def test_decision_metadata(name: str, refused_path: str | None) -> None:
    suffix = "valid" if refused_path is None else "invalid"
    text = (DECISIONS / f"{name}.{suffix}.md").read_text(encoding="utf-8")
    metadata, body = parse_frontmatter(text)
    result = vet.lint(body, "decision", metadata=cast("JSON", metadata))
    paths = [item.path for item in result.refusals]
    assert (paths == []) if refused_path is None else (refused_path in paths)


@pytest.mark.parametrize(
    ("name", "error"),
    [
        ("options", None),
        ("authority-missing", "error cue [metadata]"),
        ("options-one", "error cue [options]"),
    ],
)
def test_the_stdin_check_vets_a_decision(
    name: str,
    error: str | None,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    suffix = "valid" if error is None else "invalid"
    text = (DECISIONS / f"{name}.{suffix}.md").read_text(encoding="utf-8")
    mocker.patch.object(sys.stdin, "read", autospec=True, return_value=text)
    status = cli.main(["issue", "lint", "-", "--type", "decision"])
    out = capsys.readouterr().out
    assert status == (error is not None)
    assert error in out if error else out.endswith("0 errors, 0 warnings.\n")
