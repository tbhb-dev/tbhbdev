"""The public check_prose wrapper turns lint findings into ProseRefused."""

from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev import prose_check
from tbhbdev.pull_request import prose as pr_prose
from tbhbdev.pull_request.draft import DRAFT

if TYPE_CHECKING:
    from collections.abc import Sequence

    from pytest_mock import MockerFixture


def fake_lint(
    mocker: MockerFixture, result: list[tuple[int, str]] | None
) -> list[tuple[object, ...]]:
    calls: list[tuple[object, ...]] = []

    def lint(
        rendered: Sequence[str], first: int, *, path: Path
    ) -> list[tuple[int, str]]:
        calls.append((list(rendered), first, path, Path.cwd()))
        if result is None:
            message = "missing lint config .vale.ini"
            raise SystemExit(message)
        return result

    mocker.patch.object(pr_prose, "lint", autospec=True, side_effect=lint)
    return calls


def test_clean_text_returns_none_and_forwards_arguments(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    calls = fake_lint(mocker, [])
    assert prose_check.check_prose("one\ntwo", "the body", root=tmp_path) is None
    assert calls == [(["one", "two"], 1, DRAFT, tmp_path.resolve())]


def test_the_working_directory_is_restored(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    before = Path.cwd()
    fake_lint(mocker, [])
    prose_check.check_prose("x", "the body", root=tmp_path)
    assert Path.cwd() == before


def test_findings_become_one_line_each(mocker: MockerFixture, tmp_path: Path) -> None:
    fake_lint(mocker, [(1, "vale Google.We: avoid we"), (3, "cspell: Unknown")])
    with pytest.raises(prose_check.ProseRefused) as caught:
        prose_check.check_prose("a", "the body", root=tmp_path)
    assert str(caught.value) == (
        "the body\nline 1: vale Google.We: avoid we\nline 3: cspell: Unknown"
    )


def test_a_missing_config_is_refused(mocker: MockerFixture, tmp_path: Path) -> None:
    fake_lint(mocker, None)
    with pytest.raises(prose_check.ProseRefused) as caught:
        prose_check.check_prose("a", "the body", root=tmp_path)
    assert str(caught.value) == "the body\nmissing lint config .vale.ini"


def test_prose_refused_is_a_runtime_error() -> None:
    assert issubclass(prose_check.ProseRefused, RuntimeError)


def test_a_linter_that_cannot_run_is_refused_without_the_text(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    def broken(*_args: object, **_kwargs: object) -> list[tuple[int, str]]:
        raise FileNotFoundError(2, "No such file or directory")

    mocker.patch.object(pr_prose, "lint", autospec=True, side_effect=broken)
    with pytest.raises(prose_check.ProseRefused) as caught:
        prose_check.check_prose("the-checked-text", "the body", root=tmp_path)
    assert str(caught.value) == (
        "cannot check the body for prose: a linter cannot run "
        "(No such file or directory)"
    )
    assert caught.value.__cause__ is None
