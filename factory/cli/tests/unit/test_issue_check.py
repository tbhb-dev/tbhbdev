import json
import subprocess  # nosec B404
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any

import pytest

from tbhbdev import content_vet, issue, issue_check

if TYPE_CHECKING:
    from pathlib import Path

type IssueMap = dict[str, dict[str, object]]


def _run(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    responses: IssueMap | Exception,
    expected_code: int,
    *,
    lint_result: content_vet.CheckResult | None = None,
) -> dict[str, Any]:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert method == "GET"
            if isinstance(responses, Exception):
                raise responses
            if path not in responses:
                raise subprocess.CalledProcessError(1, ["gh", "api", path])
            return responses[path]

    monkeypatch.setattr("tbhbdev.issue_check.GhClient", Client)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_kw: lint_result or content_vet.CheckResult(),
    )
    assert issue_check.run("o/r#1", json_output=True) == expected_code
    out = capsys.readouterr().out
    if expected_code == 2:
        assert "pass" not in out
    return json.loads(out)


def _payload(kind: str = "chore", parent_type: str | None = None) -> IssueMap:
    issue: dict[str, object] = {
        "title": "Valid title",
        "body": "## Outcome\n\nValid body.",
        "type": {"name": kind.capitalize()},
        "labels": [{"name": "area:factory"}],
    }
    responses: IssueMap = {"/repos/o/r/issues/1": issue}
    if parent_type:
        issue["parent_issue_url"] = "https://api.github.com/repos/o/r/issues/10"
        responses["/repos/o/r/issues/10"] = {"type": {"name": parent_type}}
    return responses


@pytest.mark.parametrize(
    ("kind", "parent_type"),
    [("chore", None), ("epic", "Initiative"), ("feature", "Epic")],
)
def test_check_issue_pass_and_lint_findings(
    kind: str,
    parent_type: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    ok = _run(monkeypatch, capsys, _payload(kind, parent_type), 0)
    assert ok == {"schema_version": 1, "outcome": "pass", "findings": []}

    warn = content_vet.CheckResult(
        warnings=(content_vet.Finding("ci-restatement", "blocks.ac", "Warn"),)
    )
    warned = _run(monkeypatch, capsys, _payload(kind, parent_type), 0, lint_result=warn)
    assert warned["outcome"] == "pass"
    assert warned["findings"][0] == {
        "rule": "ci-restatement",
        "section": "ac",
        "severity": "warning",
        "message": "Warn",
    }

    bad = content_vet.CheckResult(
        refusals=(content_vet.Finding("cue", "blocks.outcome", "Missing"),)
    )
    failed = _run(monkeypatch, capsys, _payload(kind, parent_type), 1, lint_result=bad)
    assert failed["outcome"] == "fail"
    assert failed["findings"][0]["rule"] == "cue"


@pytest.mark.parametrize(
    "labels",
    [
        "not-a-list",
        [],
        [{"name": "role:builder"}],
        [{"name": "area:factory"}, {"name": "area:cli"}],
        [{"name": "area:Invalid"}],
    ],
    ids=["invalid-payload", "missing", "no-area", "multiple", "invalid-format"],
)
def test_check_requires_one_valid_area_label(
    labels: object,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    responses = _payload("chore")
    responses["/repos/o/r/issues/1"]["labels"] = labels
    result = _run(monkeypatch, capsys, responses, 1)
    assert result["outcome"] == "fail"
    assert any(
        f["rule"] == "area-label" and f["section"] == "labels"
        for f in result["findings"]
    )


@pytest.mark.parametrize(
    ("kind", "parent_url", "parent_type"),
    [
        ("feature", None, None),
        ("feature", "https://api.github.com/repos/o/r/issues/10", "Initiative"),
        ("epic", None, None),
        ("epic", "https://api.github.com/repos/o/r/issues/10", "Feature"),
    ],
    ids=["feat-none", "feat-wrong", "epic-none", "epic-wrong"],
)
def test_check_requires_right_parent_type(
    kind: str,
    parent_url: str | None,
    parent_type: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    responses = _payload(kind)
    responses["/repos/o/r/issues/1"]["parent_issue_url"] = parent_url
    if parent_url and parent_type:
        responses["/repos/o/r/issues/10"] = {"type": {"name": parent_type}}
    result = _run(monkeypatch, capsys, responses, 1)
    assert result["outcome"] == "fail"
    assert any(
        f["rule"] == "parent-type" and f["section"] == "parent"
        for f in result["findings"]
    )


def _feat(parent_url: object) -> dict[str, object]:
    return {
        "title": "t",
        "type": {"name": "Feature"},
        "labels": [{"name": "area:factory"}],
        "parent_issue_url": parent_url,
    }


@pytest.mark.parametrize(
    ("responses", "rule"),
    [
        ({"/repos/o/r/issues/1": []}, "api-error"),
        ({"/repos/o/r/issues/1": {"title": 123}}, "api-error"),
        ({"/repos/o/r/issues/1": {"title": "t", "body": 123}}, "api-error"),
        (
            {"/repos/o/r/issues/1": {"title": "t", "type": {"name": "Unknown"}}},
            "issue-type",
        ),
        ({"/repos/o/r/issues/1": _feat(123)}, "api-error"),
        (
            {"/repos/o/r/issues/1": _feat("https://api.github.com/other/1")},
            "api-error",
        ),
        (
            {
                "/repos/o/r/issues/1": _feat(
                    "https://api.github.com/repos/o/r/issues/10"
                ),
                "/repos/o/r/issues/10": [],
            },
            "api-error",
        ),
    ],
)
def test_check_errors(
    responses: dict[str, Any],
    rule: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    result = _run(monkeypatch, capsys, responses, 2)
    assert result["outcome"] == "error"
    assert any(f["rule"] == rule for f in result["findings"])


def test_check_invalid_reference_and_api_exception(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert issue_check.run("not-an-issue", json_output=True) == 2
    assert json.loads(capsys.readouterr().out)["findings"][0]["rule"] == "reference"

    result = _run(
        monkeypatch, capsys, subprocess.CalledProcessError(1, ["gh", "api"]), 2
    )
    assert result["outcome"] == "error"
    assert result["findings"][0]["rule"] == "api-error"


def test_check_text_output(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert method == "GET"
            return _payload("chore")[path]

    monkeypatch.setattr("tbhbdev.issue_check.GhClient", Client)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_kw: content_vet.CheckResult(
            warnings=(content_vet.Finding("ci-restatement", "blocks.ac", "Warn"),)
        ),
    )
    assert issue_check.run("o/r#1", json_output=False) == 0
    out = capsys.readouterr().out
    assert f"schema: version {content_vet.SCHEMA_VERSION}" in out
    assert "warning ci-restatement [ac] Warn" in out
    assert "outcome: pass" in out

    assert issue.main(["check", "o/r#1", "--schemas", str(tmp_path)], "tbhbdev") == 0
    assert f"schema: {tmp_path}" in capsys.readouterr().out


def _readiness_run(
    monkeypatch: pytest.MonkeyPatch,
    responses: IssueMap,
    fields: dict[str, str],
    *,
    refused: bool = False,
    argv: tuple[str, ...] = ("--set-readiness",),
) -> tuple[int, list[dict[str, str]]]:
    writes: list[dict[str, str]] = []

    class Client:
        def configure(self, repository: str) -> None:
            assert repository == "o/r"

        def rest(self, method: str, path: str) -> dict[str, object]:
            assert method == "GET"
            return responses[path]

    def read(*_a: object, **_kw: object) -> dict[str, SimpleNamespace]:
        current = fields | state
        return {k: SimpleNamespace(value=v, readable=True) for k, v in current.items()}

    state: dict[str, str] = {}

    def write(_ref: object, values: dict[str, str], **_kw: object) -> None:
        writes.append(values)
        state.update(values)

    result = content_vet.CheckResult(
        refusals=(content_vet.Finding("shape", "blocks.ac", "Bad"),) if refused else ()
    )
    monkeypatch.setattr("tbhbdev.issue_check.GhClient", Client)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint", lambda *_a, **_k: result
    )
    monkeypatch.setattr("tbhbdev.issue_check.org_fields.read_org_fields", read)
    monkeypatch.setattr("tbhbdev.issue_check.org_fields.set_org_fields", write)
    code = issue.main(["check", "o/r#1", "--json", *argv], "tbhbdev")
    return code, writes


@pytest.mark.parametrize("start", [None, "Draft", "Ready"])
@pytest.mark.parametrize("refused", [False, True])
def test_set_readiness_writes_target_once(
    start: str | None,
    refused: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    target = "Draft" if refused else "Ready"
    fields = {} if start is None else {"Readiness": start}
    code, writes = _readiness_run(
        monkeypatch, _payload("task"), fields, refused=refused
    )
    capsys.readouterr()
    assert code == (1 if refused else 0)
    assert writes == ([] if start == target else [{"Readiness": target}])
    # A rerun on the unchanged issue finds the target already set.
    _, rerun = _readiness_run(
        monkeypatch, _payload("task"), {"Readiness": target}, refused=refused
    )
    assert rerun == []


@pytest.mark.parametrize("refused", [False, True])
@pytest.mark.parametrize("hold", ["Parked", "Needs info"])
def test_set_readiness_skips_held_readiness(
    hold: str,
    refused: bool,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    fields = {"Work status": "Backlog", "Readiness": hold}
    code, writes = _readiness_run(
        monkeypatch, _payload("task"), fields, refused=refused
    )
    assert code == (1 if refused else 0)
    assert writes == []
    findings = json.loads(capsys.readouterr().out)["findings"]
    readiness = [f for f in findings if f["rule"] == "readiness"]
    assert len(readiness) == 1
    assert readiness[0]["severity"] == "warning"
    assert hold in readiness[0]["message"]


def test_set_readiness_skips_closed_issue(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    responses = _payload("task")
    responses["/repos/o/r/issues/1"]["state"] = "closed"
    code, writes = _readiness_run(monkeypatch, responses, {"Readiness": "Draft"})
    assert code == 0
    assert writes == []
    assert "closed" in capsys.readouterr().out


def test_set_readiness_drafting_a_todo_issue_returns_it_to_backlog(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fields = {"Readiness": "Ready", "Work status": "Todo"}
    code, writes = _readiness_run(monkeypatch, _payload("task"), fields, refused=True)
    assert code == 1
    assert writes == [{"Readiness": "Draft", "Work status": "Backlog"}]


def test_check_without_the_flag_never_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    code, writes = _readiness_run(monkeypatch, _payload("task"), {}, argv=())
    assert code == 0
    assert writes == []


def test_set_readiness_error_outcome_writes_nothing(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    responses = _payload("task")
    responses["/repos/o/r/issues/1"]["title"] = None
    code, writes = _readiness_run(monkeypatch, responses, {"Readiness": "Draft"})
    assert code == 2
    assert writes == []
    assert json.loads(capsys.readouterr().out)["outcome"] == "error"


@pytest.mark.parametrize("kind", ["spike", "research", "incident"])
def test_set_readiness_refuses_types_outside_the_issues_app(
    kind: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, writes = _readiness_run(monkeypatch, _payload(kind), {})
    assert code == 2
    assert writes == []
    assert json.loads(capsys.readouterr().out)["findings"][0]["rule"] == "issue-type"
