"""Tests for tbhbdev.escalate, the command that files an escalation issue."""

lazy from pathlib import Path

import pytest

from tbhbdev import escalate


@pytest.fixture
def issues_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("issues")


def run(issues: Path, *extra: str) -> int:
    argv = [
        "--issues-dir",
        str(issues),
        "--key",
        "pick-queue",
        "--title",
        "Pick the queue",
        "--evidence",
        "Both queues drop jobs under load.",
        "--recommendation",
        "Use the durable queue.",
        "--ask",
        "Approve the durable queue.",
        "--decision-search",
        "Searched the decision records for queue; none apply.",
        *extra,
    ]
    return escalate.main(argv, "tbhbdev escalate")


@pytest.mark.parametrize(
    "missing", ["--evidence", "--recommendation", "--decision-search"]
)
def test_an_item_without_one_required_part_is_refused(
    issues_dir: Path, missing: str, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = [
        "--issues-dir", str(issues_dir), "--key", "k", "--title", "T", "--ask", "A",
        "--evidence", "E", "--recommendation", "R", "--decision-search", "S",
    ]  # fmt: skip
    argv[argv.index(missing) + 1] = "  "
    assert escalate.main(argv, "tbhbdev escalate") == 1
    assert missing.removeprefix("--") in capsys.readouterr().err
    assert list(issues_dir.iterdir()) == []


def test_two_or_more_options_write_a_decision(issues_dir: Path) -> None:
    assert run(issues_dir, "--option", "Durable", "--option", "Fast") == 0
    text = (issues_dir / "pick-queue.md").read_text(encoding="utf-8")
    assert "type: Decision" in text
    assert "decider: tbhb" in text
    assert "- Durable\n- Fast" in text
    assert "Use the durable queue." in text


def test_no_options_write_a_request(issues_dir: Path) -> None:
    assert run(issues_dir) == 0
    text = (issues_dir / "pick-queue.md").read_text(encoding="utf-8")
    assert "type: Request" in text
    assert "handler: tbhb" in text
    assert "Approve the durable queue." in text


def test_one_option_is_not_a_choice_and_is_refused(
    issues_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(issues_dir, "--option", "Durable") == 1
    assert "option" in capsys.readouterr().err
    assert list(issues_dir.iterdir()) == []


def test_the_same_key_is_written_once(
    issues_dir: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(issues_dir) == 0
    first = (issues_dir / "pick-queue.md").read_text(encoding="utf-8")
    assert run(issues_dir, "--option", "Durable", "--option", "Fast") == 0
    assert "already filed" in capsys.readouterr().out
    assert (issues_dir / "pick-queue.md").read_text(encoding="utf-8") == first
    assert len(list(issues_dir.iterdir())) == 1


def test_a_key_that_is_not_a_slug_is_refused(issues_dir: Path) -> None:
    argv = ["--issues-dir", str(issues_dir), "--key", "../x", "--title", "T",
            "--ask", "A", "--evidence", "E", "--recommendation", "R",
            "--decision-search", "S"]  # fmt: skip
    assert escalate.main(argv, "tbhbdev escalate") == 1
    assert list(issues_dir.iterdir()) == []
