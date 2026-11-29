"""Describe the state of a build at its fault exit."""

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from tbhbdev.alpha.agent.run_host import draft_pr
from tbhbdev.pull_request.body import UNFINISHED_MARK

SAVE = "rescue: save failed run work"


def test_title() -> None:
    assert draft_pr.title([SAVE, "first", "second"]) == "first"
    assert draft_pr.title([SAVE]) == SAVE
    assert draft_pr.title(["a" * 101]) == "a" * 100


def test_body() -> None:
    saved = draft_pr.body(124, ["gazelle", "lint"], saved=True).lower()
    unfinished = "the last commit is an automatic save of unfinished work"
    assert saved.startswith(UNFINISHED_MARK.lower())
    assert saved.index("hit the time limit") < saved.index("gazelle, lint")
    assert saved.index("gazelle, lint") < saved.index(unfinished)
    assert saved.index(unfinished) < saved.index("has not passed review")
    for rc in (0, 9, 11, 143):
        other = draft_pr.body(rc, [], saved=False).lower()
        assert f"exit_code={rc}" in other
        assert "no record of a pre-push check" in other
        assert unfinished not in other


def test_open_draft_skips_kept_local_publication() -> None:
    written: list[tuple[str, str]] = []

    def record(name: str, text: str) -> None:
        written.append((name, text))

    run = Mock(files=SimpleNamespace(write=record))
    draft_pr.open_draft(
        run,
        Path("workspace"),
        9,
        "kept local: secret scan found a secret",
    )
    assert written == []
