import json
import shlex
import subprocess  # nosec B404
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import ANY, Mock, call

import pytest

from tbhbdev import content_vet, issue, issue_check
from tbhbdev.content import issues
from tbhbdev.guard import scan_config_path, secret_scan
from tbhbdev.identity import trailers

if TYPE_CHECKING:
    from pathlib import Path

type IssueMap = dict[str, dict[str, object]]

ISSUE = "/repos/example/demo/issues/7"
COMMENT = ["comment", "example/demo#7", "--body", "Read the report."]
VIEWER = {"data": {"viewer": {"login": "build-duty[bot]"}}}
REPO = {"full_name": "example/demo", "visibility": "public"}


def _run_comment(argv: list[str]) -> int:
    return issue.main(argv, "tbhbdev issue")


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

    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", Client)

    def lint(text: str, *_a: object, **_kw: object) -> content_vet.CheckResult:
        assert "Assisted-by" not in text
        return lint_result or content_vet.CheckResult()

    monkeypatch.setattr("tbhbdev.issue_check.content_vet.lint", lint)
    assert issue_check.run("o/r#1", json_output=True) == expected_code
    out = capsys.readouterr().out
    if expected_code == 2:
        assert "pass" not in out
    return json.loads(out)


def _payload(kind: str = "chore", parent_type: str | None = None) -> IssueMap:
    issue: dict[str, object] = {
        "title": "Valid title",
        "body": "## Outcome\n\nValid body.\n\nAssisted-by: LLM agent=codex\n",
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
        ("feature", "https://api.github.com/repos/o/r/issues/10", "Initiative"),
        ("feature", "https://api.github.com/repos/o/r/issues/10", "Feature"),
        ("epic", None, None),
        ("epic", "https://api.github.com/repos/o/r/issues/10", "Feature"),
    ],
    ids=["feat-initiative", "feat-feature", "epic-none", "epic-wrong"],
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


def test_check_accepts_feature_without_parent(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    responses = _payload("feature")
    responses["/repos/o/r/issues/1"]["parent_issue_url"] = None
    result = _run(monkeypatch, capsys, responses, 0)
    assert not any(f["rule"] == "parent-type" for f in result["findings"])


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

    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", Client)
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
    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", Client)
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


def _comment_client(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    responses: IssueMap,
    comments: list[dict[str, object]],
) -> tuple[list[tuple[str, str, object]], list[str]]:
    writes: list[tuple[str, str, object]] = []
    configured: list[str] = []

    class Client:
        def configure(self, repository: str, *, projects: bool = False) -> None:
            assert not projects
            configured.append(repository)

        def rest(self, method: str, path: str, payload: object = None) -> object:
            if method == "GET":
                if path == "/repos/o/r":
                    return {"visibility": "public", "full_name": "o/r"}
                if path == "/repos/o/r/issues/1/comments":
                    return list(comments)
                return responses[path]
            writes.append((method, path, payload))
            if method == "POST" and path == "/repos/o/r/issues/1/comments":
                assert isinstance(payload, dict)
                comments.append({"id": 900 + len(comments), "body": payload["body"]})
                return comments[-1]
            if method == "PATCH" and path.startswith("/repos/o/r/issues/comments/"):
                cid = int(path.rsplit("/", maxsplit=1)[-1])
                assert isinstance(payload, dict)
                for item in comments:
                    if item["id"] == cid:
                        item["body"] = payload["body"]
                        return item
            msg = f"unexpected call: {method} {path}"
            raise AssertionError(msg)

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", Client)
    monkeypatch.setattr(
        "tbhbdev.content.issues.git", lambda *_a, **_k: (0, str(tmp_path))
    )
    monkeypatch.setattr("tbhbdev.content.issues.resolve", lambda name, *_a, **_k: name)
    monkeypatch.setattr(
        "tbhbdev.content.issues.secret_scan.scan", lambda *_a, **_k: None
    )
    monkeypatch.setattr("tbhbdev.issue_check.pr_prose.lint", lambda *_a, **_k: [])
    return writes, configured


def test_comment_lifecycle_v1_and_v2(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = [{"id": 1, "body": "Unrelated human comment."}]
    writes, configured = _comment_client(
        monkeypatch, tmp_path, _payload("task"), comments
    )

    def run_with(lint_result: content_vet.CheckResult) -> int:
        monkeypatch.setattr(
            "tbhbdev.issue_check.content_vet.lint", lambda *_a, **_k: lint_result
        )
        code = issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev")
        capsys.readouterr()
        return code

    fail1 = content_vet.CheckResult(
        refusals=(content_vet.Finding("cue", "blocks.outcome", "Missing outcome"),)
    )
    assert run_with(fail1) == 1
    assert len(comments) == 2
    assert len(writes) == 1
    assert writes[0][0] == "POST"
    assert configured == ["o/r"]
    body1 = str(comments[1]["body"])
    assert "cue" in body1
    assert "outcome" in body1
    assert trailers.has_generated_trailer(body1)

    # V2: rerun with same fail result doesn't write.
    assert run_with(fail1) == 1
    assert len(comments) == 2
    assert len(writes) == 1

    # V1: fix -> edits existing comment to resolved, count stays 1 check comment.
    passed = content_vet.CheckResult()
    assert run_with(passed) == 0
    assert len(comments) == 2
    assert len(writes) == 2
    assert writes[1][:2] == ("PATCH", "/repos/o/r/issues/comments/901")
    body_resolved = str(comments[1]["body"])
    assert "resolved" in body_resolved.casefold()
    assert trailers.has_generated_trailer(body_resolved)

    # V2: rerun with same pass result doesn't write.
    assert run_with(passed) == 0
    assert len(comments) == 2
    assert len(writes) == 2

    # V1: fail-again -> edits the same comment with new findings.
    fail2 = content_vet.CheckResult(
        refusals=(content_vet.Finding("shape", "blocks.ac", "Missing AC"),)
    )
    assert run_with(fail2) == 1
    assert len(comments) == 2
    assert len(writes) == 3
    assert writes[2][:2] == ("PATCH", "/repos/o/r/issues/comments/901")
    body2 = str(comments[1]["body"])
    assert "shape" in body2
    assert "ac" in body2
    assert trailers.has_generated_trailer(body2)


def test_comment_scans_under_the_staged_config(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    """What the hosted job stages: no config stops the write, a config guards it."""
    real_scan = secret_scan.scan
    comments: list[dict[str, object]] = []
    writes, _ = _comment_client(monkeypatch, tmp_path, _payload("task"), comments)
    home = tmp_path / "home"
    monkeypatch.setattr("pathlib.Path.home", lambda: home)
    monkeypatch.setattr("tbhbdev.content.issues.secret_scan.scan", real_scan)
    scanned: list[Path] = []
    monkeypatch.setattr(
        secret_scan,
        "run_gitleaks",
        lambda _text, _what, config, **_k: scanned.append(config),
    )

    def run_with(refusals: tuple[content_vet.Finding, ...]) -> int:
        monkeypatch.setattr(
            "tbhbdev.issue_check.content_vet.lint",
            lambda *_a, **_k: content_vet.CheckResult(refusals=refusals),
        )
        code = issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev")
        capsys.readouterr()
        return code

    invalid = (content_vet.Finding("cue", "blocks.outcome", "Missing outcome"),)
    assert run_with(invalid) == 2
    assert writes == []
    assert scanned == []

    config = scan_config_path.resolve()
    assert config == home / ".config/gitleaks/private.toml"
    config.parent.mkdir(parents=True)
    config.write_text('[[rules]]\nid = "tbhb-private-canary"\nregex = "canary"\n')
    assert run_with(invalid) == 1
    assert [write[0] for write in writes] == ["POST"]
    assert len(scanned) == 1
    assert run_with(()) == 0
    assert [write[0] for write in writes] == ["POST", "PATCH"]
    assert writes[1][1] == "/repos/o/r/issues/comments/900"
    assert len(comments) == 1
    assert len(scanned) == 2


def test_comment_pass_without_existing_comment_posts_nothing(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = []
    writes, _ = _comment_client(monkeypatch, tmp_path, _payload("task"), comments)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_k: content_vet.CheckResult(),
    )
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 0
    capsys.readouterr()
    assert comments == []
    assert writes == []


def test_comment_skips_closed_error_and_vale_outcomes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = []
    closed_payload = _payload("task")
    closed_payload["/repos/o/r/issues/1"]["state"] = "closed"
    writes, _ = _comment_client(monkeypatch, tmp_path, closed_payload, comments)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_k: content_vet.CheckResult(
            refusals=(content_vet.Finding("cue", "blocks.outcome", "Missing"),)
        ),
    )
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 1
    capsys.readouterr()
    assert writes == []

    err_payload = _payload("task")
    err_payload["/repos/o/r/issues/1"]["title"] = None
    writes_err, _ = _comment_client(monkeypatch, tmp_path, err_payload, comments)
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 2
    capsys.readouterr()
    assert writes_err == []

    vale = Mock(return_value=[(3, "vale Google.Passive: avoid the passive voice")])
    writes_vale, _ = _comment_client(monkeypatch, tmp_path, _payload("task"), comments)
    monkeypatch.setattr("tbhbdev.issue_check.pr_prose.lint", vale)
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 2
    assert "Google.Passive" in capsys.readouterr().out
    assert writes_vale == []


def test_vale_refusal_precedes_readiness_and_comment_writes(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = []
    writes, _ = _comment_client(monkeypatch, tmp_path, _payload("task"), comments)
    field_writes = Mock()
    monkeypatch.setattr(
        "tbhbdev.issue_check.org_fields.read_org_fields",
        lambda *_a, **_k: {"Readiness": SimpleNamespace(value="Ready", readable=True)},
    )
    monkeypatch.setattr("tbhbdev.issue_check.org_fields.set_org_fields", field_writes)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_k: content_vet.CheckResult(
            refusals=(content_vet.Finding("cue", "blocks.verification", "Missing"),)
        ),
    )
    vale = Mock(return_value=[(3, "vale Google.Passive: avoid the passive voice")])
    monkeypatch.setattr("tbhbdev.issue_check.pr_prose.lint", vale)
    argv = ["check", "o/r#1", "--json", "--set-readiness", "--comment"]
    assert issue.main(argv, "tbhbdev") == 2
    assert "Google.Passive" in capsys.readouterr().out
    assert field_writes.call_args_list == []
    assert writes == []
    assert comments == []


@pytest.mark.parametrize("kind", ["spike", "research", "incident"])
def test_comment_refuses_types_outside_the_issues_app(
    kind: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = []
    writes, _ = _comment_client(monkeypatch, tmp_path, _payload(kind), comments)
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 2
    assert writes == []
    assert json.loads(capsys.readouterr().out)["findings"][0]["rule"] == "issue-type"


def test_comment_uses_outgoing_text_guard(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = []
    writes, _ = _comment_client(monkeypatch, tmp_path, _payload("task"), comments)
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_k: content_vet.CheckResult(
            refusals=(
                content_vet.Finding("cue", "blocks.outcome", "See Plans/secret.md"),
            )
        ),
    )
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 2
    assert writes == []
    assert json.loads(capsys.readouterr().out)["outcome"] == "error"


def test_comment_posting_trailer_and_invalid_comments_payload(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    comments: list[dict[str, object]] = []
    _comment_client(monkeypatch, tmp_path, _payload("task"), comments)
    monkeypatch.setattr(
        "tbhbdev.issue_check.pr_attribution.posting_value", lambda _env: "agent=codex"
    )
    monkeypatch.setattr(
        "tbhbdev.issue_check.content_vet.lint",
        lambda *_a, **_k: content_vet.CheckResult(
            refusals=(content_vet.Finding("cue", "blocks.outcome", "Missing"),)
        ),
    )
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 1
    capsys.readouterr()
    assert "Generated-by: agent=codex" in str(comments[0]["body"])

    class BadCommentsClient:
        def rest(self, _method: str, path: str, _body: object = None) -> object:
            return {} if path.endswith("/comments") else _payload("task")[path]

    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", BadCommentsClient)
    assert issue.main(["check", "o/r#1", "--json", "--comment"], "tbhbdev") == 2
    assert json.loads(capsys.readouterr().out)["findings"][0]["rule"] == "api-error"


def test_work_notes_recover_a_lost_reply_and_keep_attribution(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    posted: list[dict[str, object]] = []
    scan = Mock()

    def rest(
        method: str, path: str, payload: dict[str, object] | None = None
    ) -> object:
        if path == f"{ISSUE}/comments?per_page=100&page=1":
            return [{"body": "An unrelated comment"}] * 100
        if path == f"{ISSUE}/comments?per_page=100&page=2":
            return posted
        if path == "/repos/example/demo/issues/comments/101":
            return {"issue_url": f"https://api.github.com{ISSUE}"}
        if path == "/repos/example/demo":
            return REPO
        assert (method, path) == ("POST", f"{ISSUE}/comments")
        assert payload is not None
        assert payload["body"] == scan.call_args.args[0]
        posted.append({"id": 101 + len(posted), **payload})
        if len(posted) == 1:
            message = "response lost after append"
            raise OSError(message)
        return posted[-1]

    audit = tmp_path / "audit.jsonl"
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(audit))
    api = SimpleNamespace(rest=rest, graphql=Mock(return_value=VIEWER))
    monkeypatch.setattr("tbhbdev.content.issues.GitHubClient", Mock(return_value=api))
    monkeypatch.setattr("tbhbdev.content.issues._scan", scan)
    vet = Mock(return_value=content_vet.CheckResult())
    monkeypatch.setattr("tbhbdev.content.issues.check", vet)

    command = ["comment", "example/demo#7", "--request-id"]
    evidence = shlex.split("verify-7 --kind evidence --body 'Read the `report`.'")
    assert _run_comment([*command, *evidence]) == 2
    assert "response lost after append (request ID verify-7)" in capsys.readouterr().err
    for _ in range(2):
        assert _run_comment([*command, *evidence]) == 0
        assert json.loads(capsys.readouterr().out) == {"id": posted[0]["id"]}
    assert len(posted) == 1
    body = str(posted[0]["body"])
    assert "Work note kind: evidence" in body
    assert "tbhbdev-note:" in body

    correction = shlex.split(
        """decide-7 --kind decision --corrects 101 --original-author Riley
        --original-time 2026-12-05T12:00:00Z --body 'Use corrected `report.json`.'"""
    )
    assert _run_comment([*command, *correction]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": 102}
    body = str(posted[1]["body"])
    assert "issues/7#issuecomment-101" in body
    assert "Original author: <code>Riley</code>" in body
    assert "Original time: <code>2026-12-05T12:00:00Z</code>" in body
    assert "Authenticated duty: `build-duty[bot]`" in body
    assert vet.call_args.kwargs["variant_schema"].name == "issue-comment.work-note.cue"
    entries = list(map(json.loads, audit.read_text(encoding="utf-8").splitlines()))
    assert [(entry["verb"], entry["scan"]) for entry in entries] == [
        ("add_comment", "pass")
    ] * 2


@pytest.fixture
def note_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Mock:
    api = Mock()
    api.graphql.return_value = VIEWER
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr("tbhbdev.content.issues.GitHubClient", Mock(return_value=api))
    monkeypatch.setattr("tbhbdev.content.issues._scan", Mock())
    monkeypatch.setattr(
        "tbhbdev.content.issues.check", Mock(return_value=content_vet.CheckResult())
    )
    return api


def test_dry_run_previews_a_scanned_note_without_writing(
    note_client: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    note_client.rest.return_value = REPO
    assert _run_comment([*COMMENT, "--dry-run"]) == 0
    preview = json.loads(capsys.readouterr().out)["body"]
    assert "Work note kind: update" in preview
    assert "Read the report." in preview
    note_client.rest.assert_called_once_with("GET", "/repos/example/demo")
    assert not (tmp_path / "journal").exists()


def test_invalid_note_refused_before_contacting_github(
    note_client: Mock,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    refusal = content_vet.Finding("work-note", "", "Invalid work note")
    monkeypatch.setattr(
        "tbhbdev.content.issues.check",
        Mock(return_value=content_vet.CheckResult((refusal,))),
    )
    assert _run_comment(COMMENT) == 1
    assert "Invalid work note" in capsys.readouterr().err
    note_client.graphql.assert_not_called()
    note_client.rest.assert_not_called()


def test_note_requires_an_authenticated_duty(
    note_client: Mock, capsys: pytest.CaptureFixture[str]
) -> None:
    note_client.graphql.return_value = {"data": {"viewer": {"login": "invalid login"}}}
    assert _run_comment(COMMENT) == 1
    assert "cannot confirm the authenticated duty" in capsys.readouterr().err
    note_client.rest.assert_not_called()


def test_correction_refuses_a_comment_from_another_issue(
    note_client: Mock, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    note_client.rest.side_effect = [
        REPO,
        {"issue_url": f"https://api.github.com{ISSUE}1"},
    ]
    assert _run_comment([*COMMENT, "--corrects", "101"]) == 1
    assert "the corrected comment must belong to this issue" in capsys.readouterr().err
    assert note_client.rest.call_count == 2
    assert not (tmp_path / "audit.jsonl").exists()


@pytest.mark.parametrize(
    ("comments", "message"),
    [
        ({}, "work note recovery could not read issue comments"),
        ([], "work note outcome is uncertain because its marker was not found"),
    ],
)
def test_unconfirmed_write_stays_pending(
    note_client: Mock,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    comments: object,
    message: str,
) -> None:
    note_client.rest.side_effect = [REPO, {"id": 0}, REPO, comments]
    argv = [*COMMENT, "--request-id", "unconfirmed"]
    assert _run_comment(argv) == 2
    assert "GitHub returned no comment ID" in capsys.readouterr().err
    assert _run_comment(argv) == 2
    assert message in capsys.readouterr().err
    assert note_client.rest.call_args_list == [
        call("GET", "/repos/example/demo"),
        call("POST", f"{ISSUE}/comments", ANY),
        call("GET", "/repos/example/demo"),
        call("GET", f"{ISSUE}/comments?per_page=100&page=1"),
    ]
    assert not (tmp_path / "audit.jsonl").exists()


def _skip_run(
    monkeypatch: pytest.MonkeyPatch, outcome: dict[str, object] | Exception
) -> list[str]:
    paths: list[str] = []

    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            assert method == "GET"
            paths.append(path)
            if isinstance(outcome, Exception):
                raise outcome
            return outcome

    monkeypatch.setattr("tbhbdev.issue.GitHubClient", Client)
    return paths


@pytest.mark.parametrize("kind", ["Incident", "Problem", "Request", "Decision", None])
def test_skip_other_types_leaves_other_issue_types_alone(
    kind: str | None,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    paths = _skip_run(monkeypatch, {"type": {"name": kind} if kind else None})
    check = Mock(side_effect=AssertionError("must not check"))
    monkeypatch.setattr("tbhbdev.issue.issue_check.run", check)

    code = issue.main(["check", "o/r#1", "--skip-other-types"], "tbhbdev")

    assert code == 0
    assert paths == ["/repos/o/r/issues/1"]
    check.assert_not_called()
    assert "skipped" in capsys.readouterr().out


def test_skip_other_types_checks_the_issues_app_types(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _skip_run(monkeypatch, {"type": {"name": "Feature"}})
    check = Mock(return_value=0)
    monkeypatch.setattr("tbhbdev.issue.issue_check.run", check)

    argv = ["check", "o/r#1", "--skip-other-types", "--set-readiness", "--comment"]
    assert issue.main(argv, "tbhbdev") == 0
    check.assert_called_once_with(
        "o/r#1",
        json_output=False,
        schemas=content_vet.SCHEMAS,
        set_readiness=True,
        comment=True,
    )


@pytest.mark.parametrize(
    "failure",
    [
        subprocess.CalledProcessError(1, ["gh", "api"]),
        OSError("no gh"),
        ValueError("bad json"),
    ],
)
def test_skip_other_types_fails_when_the_type_read_fails(
    failure: Exception,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    _skip_run(monkeypatch, failure)
    check = Mock()
    monkeypatch.setattr("tbhbdev.issue.issue_check.run", check)

    assert issue.main(["check", "o/r#1", "--skip-other-types"], "tbhbdev") == 2
    check.assert_not_called()
    assert "cannot read the issue type" in capsys.readouterr().err


def test_skip_other_types_needs_a_reference(
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert issue.main(["check", "nope", "--skip-other-types"], "tbhbdev") == 2
    assert "owner/repo#N" in capsys.readouterr().err


def test_forced_api_error_fails_and_leaves_readiness_alone(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    class Client:
        def rest(self, method: str, path: str) -> dict[str, object]:
            raise subprocess.CalledProcessError(1, ["gh", "api", method, path])

    writes = Mock()
    monkeypatch.setattr("tbhbdev.issue_check.GitHubClient", Client)
    monkeypatch.setattr("tbhbdev.issue_check.org_fields.set_org_fields", writes)
    monkeypatch.setattr("tbhbdev.issue_check.issues.add_comment", writes)

    argv = ["check", "o/r#1", "--json", "--set-readiness", "--comment"]
    assert issue.main(argv, "tbhbdev") == 2
    assert json.loads(capsys.readouterr().out)["outcome"] == "error"
    writes.assert_not_called()


def test_scan_outside_a_worktree_runs_from_the_current_directory(
    private_issue_scans: list[tuple[str, str]],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    monkeypatch.setattr(issues, "git", Mock(return_value=(128, "")))
    monkeypatch.chdir(tmp_path)
    api = Mock(rest=Mock(return_value={"full_name": "o/r", "visibility": "private"}))
    issues.add_comment(issues.IssueRef("o", "r", 7), "Ready", client=api, dry_run=True)
    assert private_issue_scans == [("Ready", "issue comment")]
