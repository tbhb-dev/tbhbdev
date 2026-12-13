from pathlib import Path
from typing import TYPE_CHECKING, ClassVar

import pytest

from tbhbdev import cli
from tbhbdev.content import issue_client, issues
from tbhbdev.content.issue.edit import IssueEdit, edit_issue
from tbhbdev.support.vale import ValeUnavailableError

if TYPE_CHECKING:
    from collections.abc import Callable

    from pytest_mock import MockerFixture


@pytest.fixture(autouse=True)
def vale_stub(mocker: MockerFixture) -> object:
    return mocker.patch.object(
        issue_client, "vale_errors", autospec=True, return_value=[]
    )


@pytest.fixture(autouse=True)
def prose_lint_stub(mocker: MockerFixture, tmp_path: Path) -> object:
    mocker.patch(
        "tbhbdev.issue.move_touches.root", autospec=True, return_value=tmp_path
    )
    return mocker.patch(
        "tbhbdev.pull_request.prose.lint", autospec=True, return_value=[]
    )


@pytest.fixture
def setup_move_touches(
    mocker: MockerFixture, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[[type], object]:
    def _setup(client_cls: type) -> object:
        client = mocker.patch(
            "tbhbdev.issue.move_touches.GitHubClient",
            autospec=True,
            side_effect=client_cls,
        )
        mocker.patch.object(issues, "_scan", autospec=True, return_value=None)
        monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
        monkeypatch.setenv("HOME", str(tmp_path))
        return client

    return _setup


def _make_move_touches_client(
    issues_by_number: dict[int, dict[str, object]],
    edits_by_number: dict[int, list[dict[str, object]]],
) -> type:
    class Client:
        patched: ClassVar[dict[str, dict[str, object]]] = {}

        def configure(self, _repo: str, *, projects: bool = False) -> None:
            _ = projects

        def rest(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> object:
            if method == "GET" and path == "/repos/o/r":
                return {"full_name": "o/r", "visibility": "public"}
            if method == "GET" and path.startswith("/repos/o/r/issues?"):
                empty: list[dict[str, object]] = []
                return (
                    list(issues_by_number.values())
                    if path.endswith("page=1")
                    else empty
                )
            if method == "GET" and path.startswith("/repos/o/r/issues/"):
                number = int(path.rsplit("/", 1)[-1])
                return dict(issues_by_number[number])
            if method == "PATCH" and path.startswith("/repos/o/r/issues/"):
                number = int(path.rsplit("/", 1)[-1])
                assert payload is not None
                Client.patched[path] = dict(payload)
                updated = {**issues_by_number[number], **payload}
                issues_by_number[number] = updated
                return updated
            msg = f"unexpected REST call: {method} {path}"
            raise AssertionError(msg)

        def graphql(
            self, _query: str, variables: dict[str, object]
        ) -> dict[str, object]:
            number = int(str(variables["number"]))
            if number not in edits_by_number:
                return {"data": None}
            nodes = edits_by_number[number]
            return {
                "data": {
                    "repository": {"issue": {"userContentEdits": {"nodes": nodes}}}
                }
            }

    return Client


def test_move_touches_moves_preamble_and_section_lines_and_preserves_record(
    setup_move_touches: Callable[[type], object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    record = (
        '\n\n```json tbhbdev-record\n{\n  "version": 1,\n'
        '  "values": {\n    "Source": "Review"\n  }\n}\n```\n'
    )
    issues_by_number: dict[int, dict[str, object]] = {
        1: {
            "number": 1,
            "title": "Imported preamble",
            "version": 1,
            "body": "Touches: `a.py`\n\n## Context\n\nBody one." + record,
        },
        2: {
            "number": 2,
            "title": "Imported section",
            "version": 1,
            "body": (
                "## Outcome\n\nGoal.\n\nTouches: `b.py`\n\n"
                "## Context\n\nBody two.\n```\n## Not a heading\n```\n\n"
                "## Verification\n\n- V1\n"
            ),
        },
        3: {
            "number": 3,
            "title": "Already moved",
            "version": 1,
            "body": "## Context\n\nBody three.\n\nTouches: `c.py`\n",
        },
        7: {
            "number": 7,
            "title": "No blank after touches",
            "version": 1,
            "body": "Touches: `g.py`\n## Context\n\nBody seven.\n",
        },
        11: {
            "number": 11,
            "title": "Starting points name",
            "version": 1,
            "body": "Starting points: `k.py`\n\n## Context\n\nBody eleven.\n",
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    setup_move_touches(client_cls)

    targets = ["o/r#1", "o/r#2", "o/r#3", "o/r#7", "o/r#11"]
    assert cli.main(["issue", "move-touches", *targets]) == 0
    out = capsys.readouterr().out
    assert "Updated o/r#1" in out
    assert "Updated o/r#2" in out
    assert "Unchanged o/r#3" in out
    assert "Updated o/r#7" in out
    assert "Updated o/r#11" in out
    assert client_cls.patched["/repos/o/r/issues/1"]["body"] == (
        "## Context\n\nBody one.\n\nTouches: `a.py`" + record
    )
    assert client_cls.patched["/repos/o/r/issues/2"]["body"] == (
        "## Outcome\n\nGoal.\n\n"
        "## Context\n\nBody two.\n```\n## Not a heading\n```\n\nTouches: `b.py`\n\n"
        "## Verification\n\n- V1\n"
    )
    assert client_cls.patched["/repos/o/r/issues/7"]["body"] == (
        "## Context\n\nBody seven.\n\nTouches: `g.py`\n"
    )
    assert client_cls.patched["/repos/o/r/issues/11"]["body"] == (
        "## Context\n\nBody eleven.\n\nStarting points: `k.py`\n"
    )
    assert "/repos/o/r/issues/3" not in client_cls.patched


def test_move_touches_skips_and_lists_human_edited_issues(
    setup_move_touches: Callable[[type], object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        4: {
            "number": 4,
            "title": "Human edited",
            "version": 1,
            "body": "Touches: `d.py`\n\n## Context\n\nBody four.\n",
        },
        5: {
            "number": 5,
            "title": "Bot edited",
            "version": 1,
            "body": "Touches: `e.py`\n\n## Context\n\nBody five.\n",
        },
    }
    edits_by_number: dict[int, list[dict[str, object]]] = {
        4: [
            {"editor": {"login": "alice", "__typename": "User"}},
            {"editor": {"login": "alice", "__typename": "User"}},
            {"editor": None},
        ],
        5: [{"editor": {"login": "tbhbdev[bot]", "__typename": "Bot"}}],
    }
    client_cls = _make_move_touches_client(issues_by_number, edits_by_number)
    setup_move_touches(client_cls)

    assert cli.main(["issue", "move-touches", "o/r#4", "o/r#5"]) == 0
    out = capsys.readouterr().out
    assert "Skipped o/r#4: edited by alice, unknown\n" in out
    assert "Updated o/r#5" in out
    assert "/repos/o/r/issues/4" not in client_cls.patched
    assert "/repos/o/r/issues/5" in client_cls.patched


def test_move_touches_dry_run_on_repo(
    setup_move_touches: Callable[[type], object],
    capsys: pytest.CaptureFixture[str],
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        6: {
            "number": 6,
            "title": "Repo issue",
            "version": 1,
            "body": "Touches: `f.py`\n\n## Context\n\nBody six.\n",
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    setup_move_touches(client_cls)

    assert cli.main(["issue", "move-touches", "o/r", "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "Would update o/r#6" in out
    assert client_cls.patched == {}


def test_move_touches_error_exits(
    setup_move_touches: Callable[[type], object],
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        8: {
            "number": 8,
            "title": "Stale",
            "version": 1,
            "body": "Touches: `h.py`\n\n## Context\n\nBody eight.\n",
        },
    }
    base_cls = _make_move_touches_client(issues_by_number, {})
    calls = 0

    class StaleClient(base_cls):  # type: ignore[valid-type, misc]
        def rest(
            self, method: str, path: str, payload: dict[str, object] | None = None
        ) -> object:
            nonlocal calls
            if method == "GET" and path == "/repos/o/r/issues/8":
                calls += 1
                res = super().rest(method, path, payload)
                if calls > 1:
                    res["version"] = 2  # type: ignore[index]
                return res
            return super().rest(method, path, payload)

    client_mock = setup_move_touches(StaleClient)

    assert cli.main(["issue", "move-touches", "bad-target"]) == 64
    assert cli.main(["issue", "move-touches", "o/r#8"]) == 1

    class ErrorClient(base_cls):  # type: ignore[valid-type, misc]
        def rest(self, *_args: object, **_kwargs: object) -> object:
            msg = "boom"
            raise OSError(msg)

    client_mock.side_effect = ErrorClient  # type: ignore[attr-defined]
    assert cli.main(["issue", "move-touches", "o/r#8"]) == 2


@pytest.mark.parametrize("extra", [[], ["--dry-run"]], ids=["write", "dry-run"])
def test_move_touches_refuses_body_with_vale_error_before_any_write(
    setup_move_touches: Callable[[type], object],
    prose_lint_stub: object,
    capsys: pytest.CaptureFixture[str],
    extra: list[str],
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        9: {
            "number": 9,
            "title": "Vale error",
            "version": 1,
            "body": "Touches: `i.py`\n\n## Context\n\nBody nine.\n",
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    checked: list[list[str]] = []

    def refuse(
        lines: list[str], *_args: object, **_kwargs: object
    ) -> list[tuple[int, str]]:
        checked.append(lines)
        return [(3, "Vale.Error")]

    setup_move_touches(client_cls)
    prose_lint_stub.side_effect = refuse  # type: ignore[attr-defined]

    assert cli.main(["issue", "move-touches", "o/r#9", *extra]) == 1
    assert "line 3: Vale.Error" in capsys.readouterr().err
    assert checked == [["## Context", "", "Body nine.", "", "Touches: `i.py`"]]
    assert client_cls.patched == {}


def test_move_touches_lints_context_first_body_as_issue_with_vale_only(
    setup_move_touches: Callable[[type], object],
    prose_lint_stub: object,
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        10: {
            "number": 10,
            "title": "Starts with context",
            "version": 1,
            "body": "Touches: `j.py`\n\n## Context\n\nBody ten.\n",
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    calls: list[tuple[list[str], int, dict[str, object]]] = []

    def record(lines: list[str], first: int, **kwargs: object) -> list[tuple[int, str]]:
        calls.append((lines, first, kwargs))
        return []

    setup_move_touches(client_cls)
    prose_lint_stub.side_effect = record  # type: ignore[attr-defined]

    assert cli.main(["issue", "move-touches", "o/r#10"]) == 0
    assert calls == [
        (
            ["## Context", "", "Body ten.", "", "Touches: `j.py`"],
            1,
            {
                "path": Path(".github/ISSUE_BODY.md"),
                "drop": frozenset(),
                "vale_only": True,
            },
        )
    ]
    assert client_cls.patched["/repos/o/r/issues/10"]["body"].startswith("## Context")


def test_move_touches_keeps_touches_outside_four_backtick_fence(
    setup_move_touches: Callable[[type], object],
) -> None:
    issues_by_number: dict[int, dict[str, object]] = {
        9: {
            "number": 9,
            "title": "Four-backtick fence",
            "version": 1,
            "body": (
                "Touches: `i.py`\n\n"
                "## Context\n\nBody.\n\n"
                "````\n```\n## Notes\n```\n````\n\n"
                "## Verification\n\n- V1\n"
            ),
        },
    }
    client_cls = _make_move_touches_client(issues_by_number, {})
    setup_move_touches(client_cls)

    assert cli.main(["issue", "move-touches", "o/r#9"]) == 0
    assert client_cls.patched["/repos/o/r/issues/9"]["body"] == (
        "## Context\n\nBody.\n\n"
        "````\n```\n## Notes\n```\n````\n\n"
        "Touches: `i.py`\n\n"
        "## Verification\n\n- V1\n"
    )


def test_vale_error_refuses_each_issue_writer_before_any_request(
    mocker: MockerFixture,
    vale_stub: object,
) -> None:
    def errors(_text: str) -> list[tuple[int, str]]:
        return [(2, "project.Rule: Avoid it.")]

    class Client:
        sent: ClassVar[list[str]] = []

        def rest(self, method: str, path: str, _body: object = None) -> object:
            if method == "GET":
                return {"full_name": "o/r", "visibility": "public"}
            self.sent.append(path)
            return {}

    mocker.patch.object(issues, "_scan", autospec=True, return_value=None)
    vale_stub.side_effect = errors  # type: ignore[attr-defined]
    ref = issues.IssueRef("o", "r", 1)
    api = Client()
    writes = (
        lambda: issues.create_issue("o/r", "T", "Bad", issue_type="Task", client=api),
        lambda: issues.create_issue(
            "o/r", "T", "Bad", issue_type="Task", client=api, dry_run=True
        ),
        lambda: issues.add_comment(ref, "Bad", client=api),
        lambda: issues.add_comment(ref, "Bad", client=api, dry_run=True),
        lambda: issues.update_comment(ref, 5, "Bad", client=api),
    )
    for write in writes:
        with pytest.raises(issues.Refused, match=r"\nline 2: vale project\.Rule"):
            write()
    assert api.sent == []


def test_unavailable_vale_refuses_prose_without_echoing_text(
    vale_stub: object,
) -> None:
    def missing(_text: str) -> list[tuple[int, str]]:
        raise FileNotFoundError

    vale_stub.side_effect = missing  # type: ignore[attr-defined]
    with pytest.raises(issues.Refused, match=r"^cannot check issue body for prose$"):
        issue_client.check_private_and_prose("Secret text", "issue body", "PUBLIC")


def test_missing_vale_config_skips_the_prose_check_with_a_notice(
    vale_stub: object, capsys: pytest.CaptureFixture[str]
) -> None:
    def unavailable(_text: str) -> list[tuple[int, str]]:
        message = "missing lint config .vale.ini in /site-packages"
        raise ValeUnavailableError(message)

    vale_stub.side_effect = unavailable  # type: ignore[attr-defined]
    issue_client.check_private_and_prose("Fine text", "issue body", "PUBLIC")
    assert capsys.readouterr().err == (
        "skipping prose check for issue body: no Vale config\n"
    )


def test_issue_edit_dry_run_skips_trailers_and_item_id_colons(
    mocker: MockerFixture, vale_stub: object
) -> None:
    seen: list[str] = []

    def errors(text: str) -> list[tuple[int, str]]:
        seen.append(text)
        lines = enumerate(text.splitlines(), 1)
        return [
            (n, "project.Rule: Avoid it.") for n, ln in lines if ":" in ln or ";" in ln
        ]

    mocker.patch.object(issues, "_scan", autospec=True, return_value=None)
    vale_stub.side_effect = errors  # type: ignore[attr-defined]
    result = _dry_run_edit(BODY)
    assert result["changed_keys"] == ["body"]
    assert "- AC1  It works" in seen[0]
    assert "- V1  Checked" in seen[0]
    assert ":" not in seen[0]
    assert ";" not in seen[0]
    assert len(seen[0].splitlines()) == len(BODY.splitlines())


def test_issue_edit_dry_run_still_refuses_prose_semicolon(
    mocker: MockerFixture, vale_stub: object
) -> None:
    def errors(text: str) -> list[tuple[int, str]]:
        lines = enumerate(text.splitlines(), 1)
        return [(n, "project.Rule: Avoid it.") for n, ln in lines if ";" in ln]

    mocker.patch.object(issues, "_scan", autospec=True, return_value=None)
    vale_stub.side_effect = errors  # type: ignore[attr-defined]
    body = BODY.replace("Old.", "Old; stale.")
    with pytest.raises(issues.Refused, match=r"\nline 3: vale project\.Rule"):
        _dry_run_edit(body, sections={"Notes": "Changed."})


def _dry_run_edit(body: str, sections: dict[str, str] | None = None) -> dict:
    class Client:
        def rest(self, _method: str, path: str, _body: object = None) -> object:
            if path.endswith("/issues/1"):
                return {"title": "T", "body": body, "version": 1}
            return {"full_name": "o/r", "visibility": "public"}

    return edit_issue(
        issues.IssueRef("o", "r", 1),
        IssueEdit(sections=sections or {"Outcome": "Done."}),
        client=Client(),
        dry_run=True,
    )


BODY = (
    "## Outcome\n\nOld.\n\n## Acceptance criteria\n\n- AC1: It works\n\n"
    "## Verification\n\n- V1: Checked\n\n"
    "Assisted-by: LLM harness=claude-code;model=anthropic:claude-opus-5-5\n"
    "Generated-by: LLM session=abc;subagent=def;started_at=2026-01-01T00:00:00Z\n"
)
