import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
lazy import pytest_mock

from tbhbdev import cli


def test_comment_posts_from_an_installed_build(tmp_path: Path) -> None:
    source = Path(__file__).absolute().parents[2]
    package = tmp_path / "venv/lib/python3.15/site-packages/tbhbdev"
    shutil.copytree(
        source / "src/tbhbdev",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "BUILD.bazel"),
        ignore_dangling_symlinks=True,
    )

    script = r"""
from unittest.mock import patch

from tbhbdev import cli

with (
    patch("tbhbdev.content.issues.GitHubClient") as github,
    patch("tbhbdev.content.issues._scan"),
    patch("tbhbdev.content.issue_client.vale_errors", return_value=[]),
):
    client = github.return_value
    client.graphql.return_value = {"data": {"viewer": {"login": "reviewer"}}}
    client.rest.side_effect = [
        {"full_name": "example/demo", "visibility": "public"},
        {"id": 42},
    ]
    note = "Looks good."
    status = cli.main(["issue", "comment", "example/demo#7", "--body", note])
    if status:
        raise SystemExit(status)
    method, path, payload = client.rest.call_args.args
    assert (method, path) == ("POST", "/repos/example/demo/issues/7/comments")
    assert f"\n\n{note}\n\n<!-- tbhbdev-note:" in payload["body"]
"""
    env = os.environ | {
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join(
            [str(package.parent), os.environ.get("PYTHONPATH", "")]
        ),
        "TBHBDEV_AUDIT_LOG": str(tmp_path / "audit.jsonl"),
        "TBHBDEV_ISSUE_JOURNAL": str(tmp_path / "journal"),
        "XDG_CONFIG_HOME": str(tmp_path),
        "XDG_DATA_HOME": str(tmp_path),
    }
    env.pop("TBHBDEV_ISSUE_WRITER", None)
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"id": 42}


@pytest.fixture
def vale_clean() -> None:
    """Exercise Vale's config selection and alert handling in the edit test."""


def test_edit_outside_checkout_keeps_attribution_and_sets_org_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: pytest_mock.MockerFixture
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit"))
    footer = "Generated-by: LLM generator\nAssisted-by: LLM assistant\n"
    path = "/repos/example/demo/issues/7"
    issue = {
        "title": "Example",
        "body": f"## Context\n\nExisting prose.\n\n{footer}",
        "node_id": "I7",
    }
    fields = {"Status": "Todo", "Priority": "High", "Readiness": "Ready"}
    declarations = [
        {
            "name": name,
            "id": name,
            "dataType": "SINGLE_SELECT",
            "visibility": "ALL",
            "options": [{"id": value, "name": value}],
        }
        for name, value in fields.items()
    ]
    saved: dict[str, str] = {}
    checked: list[str] = []

    def rest(method: str, route: str, payload: dict[str, str] | None = None) -> object:
        if (method, route) == ("GET", "/repos/example/demo"):
            return {"visibility": "public", "full_name": "example/demo"}
        assert route == path
        issue.update(payload or {})
        return dict(issue)

    def graphql(query: str, variables: dict[str, list[dict[str, str]]]) -> object:
        if "issueFields(" in query:
            return {"data": {"organization": {"issueFields": {"nodes": declarations}}}}
        if "setIssueFieldValue" in query:
            saved.update(
                {
                    field["fieldId"]: field["singleSelectOptionId"]
                    for field in variables["fields"]
                }
            )
            return {"data": {"setIssueFieldValue": {"issue": {"id": "I7"}}}}
        assert "issueFieldValues" in query
        nodes = [
            {"field": {"name": name}, "selected": value}
            for name, value in saved.items()
        ]
        return {
            "data": {"repository": {"issue": {"issueFieldValues": {"nodes": nodes}}}}
        }

    def vale(argv: list[str], *, cwd: Path) -> subprocess.CompletedProcess[str]:
        assert "BasedOnStyles = Vale" in (cwd / ".vale.ini").read_text()
        text = (cwd / argv[-1]).read_text()
        checked.append(text)
        line = text.splitlines().index("Existing prose.") + 1
        alerts = {
            "text.md": [{"Line": line, "Check": "Vale.Rule", "Message": "Existing"}]
        }
        return subprocess.CompletedProcess(argv, 1, json.dumps(alerts), "")

    client = mocker.patch("tbhbdev.content.issues.GitHubClient", autospec=True)
    mocker.patch("tbhbdev.content.issues._scan", autospec=True)
    mocker.patch(
        "tbhbdev.support.vale.tools.find_tool", autospec=True, return_value="vale"
    )
    mocker.patch("tbhbdev.support.vale.tools.run", autospec=True, side_effect=vale)
    api = client.return_value
    api.rest.side_effect = rest
    api.graphql.side_effect = graphql
    argv = [
        "issue",
        "edit",
        "example/demo#7",
        "--section",
        "Context=Existing prose.\n\nNew paragraph.",
        "--field",
        "Status=Todo",
        "--field",
        "Priority=High",
        "--field",
        "Readiness=Ready",
    ]
    assert cli.main(argv) == 0
    stored = api.graphql("issueFieldValues", {})["data"]["repository"]["issue"][
        "issueFieldValues"
    ]["nodes"]

    assert issue["body"].endswith(f"\n\n{footer}")
    assert "New paragraph." in issue["body"]
    assert {field["field"]["name"]: field["selected"] for field in stored} == fields
    assert len(checked) == 2
