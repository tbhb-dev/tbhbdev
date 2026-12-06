import json
import subprocess
from functools import partial
lazy from pathlib import Path

import pytest

from tbhbdev import secrets
from tbhbdev.agent import credentials as agent_credentials
from tbhbdev.agent import model as agent_model
from tbhbdev.agent.decisions import config as agent_config
from tbhbdev.content import issue_client
from tbhbdev.content import issues as cw
from tbhbdev.gh_app import api as gh_app_api

REF = cw.IssueRef("example", "demo", 7)
ITEM: cw.Json = {"data": {"addProjectV2ItemById": {"item": {"id": "ITEM"}}}}
create_demo = partial(
    cw.create_issue, "example/demo", "Title", "Body", issue_type="Task"
)


@pytest.fixture(autouse=True)
def _isolate(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def noop(*_args: object, **_kwargs: object) -> None:
        pass

    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setattr(cw, "_scan", noop)


def _agent_table(**account_extra: object) -> dict[str, object]:
    return {
        "launch_wait_seconds": 5,
        "agy_timeout": "5m",
        "kill_grace_seconds": 5,
        "sockets_dir": "/run/example/sockets",
        "sandbox": {
            "audit_dir": "/run/example/audit",
            "path": {"linux": ["/usr/bin"], "macos": ["/usr/bin"]},
        },
        "credentials": {"agent": {"signing": "v/i/k", **account_extra}},
        "claude": {"default_profile": "d", "profiles": {"d": {"token": "v/i/f"}}},
        "host": [
            {
                "name": "box",
                "os": "linux",
                "shell": "bash",
                "account": "agent",
                "accounts": ["agent"],
            }
        ],
    }


def test_issues_app_config_and_token(monkeypatch: pytest.MonkeyPatch) -> None:
    parsed = agent_config.parse(
        _agent_table(issues_app_client_id="v/i/c", issues_app_pem="v/i/p")
    )
    cred = parsed.credentials[0]
    assert (cred.issues_app_client_id, cred.issues_app_pem) == ("v/i/c", "v/i/p")
    without = agent_config.parse(_agent_table())
    assert (
        without.credentials[0].issues_app_client_id,
        without.credentials[0].issues_app_pem,
    ) == (None, None)
    with pytest.raises(agent_model.Invalid, match="issues_app_pem is required"):
        agent_config.parse(_agent_table(issues_app_client_id="v/i/c"))
    with pytest.raises(agent_model.Invalid, match="issues_app_client_id is required"):
        agent_config.parse(_agent_table(issues_app_pem="v/i/p"))

    mint_calls: list[tuple[str, dict[str, str]]] = []
    monkeypatch.setattr(secrets, "read", {"v/i/c": "cid", "v/i/p": "pem"}.__getitem__)

    def fake_mint(
        _env: object,
        *,
        app_id: str,
        pem: str,
        repository: str,
        permissions: dict[str, str],
    ) -> gh_app_api.Minted:
        assert (app_id, pem) == ("cid", "pem")
        mint_calls.append((repository, permissions))
        return gh_app_api.Minted("app-tok", 3600)

    monkeypatch.setattr(gh_app_api, "mint_token", fake_mint)
    assert agent_credentials.issues_token(cred, "example/demo") == "app-tok"
    assert (
        agent_credentials.issues_token(cred, "example/demo", projects=True) == "app-tok"
    )
    assert mint_calls == [
        ("example/demo", {"issues": "write"}),
        ("example/demo", {"issues": "write", "organization_projects": "write"}),
    ]
    with pytest.raises(agent_model.Invalid, match="issues App credentials"):
        agent_credentials.issues_token(without.credentials[0], "example/demo")

    monkeypatch.setattr(agent_credentials.agent_settings, "load", lambda: parsed)
    assert agent_credentials.issues_write_token("example/demo") == "app-tok"
    monkeypatch.setattr(agent_credentials.agent_settings, "load", lambda: without)
    with pytest.raises(agent_model.Invalid, match="issues App credentials"):
        agent_credentials.issues_write_token("example/demo")


def test_default_client(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    calls: list[tuple[list[str], cw.Json | None, dict[str, str] | None]] = []
    token_requests: list[tuple[str, bool]] = []
    app_cred, project_cred = "example-issues-app", "example-issues-project"
    monkeypatch.setenv("GH_TOKEN", "caller-login")
    monkeypatch.setenv("GITHUB_TOKEN", "caller-env")

    def fake_write_token(repository: str, *, projects: bool = False) -> str:
        token_requests.append((repository, projects))
        return project_cred if projects else app_cred

    monkeypatch.setattr(
        issue_client.agent_credentials, "issues_write_token", fake_write_token
    )

    def run(
        argv: list[str], *, env: dict[str, str] | None = None, **kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        assert (kwargs["capture_output"], kwargs["text"], kwargs["check"]) == (
            True,
            True,
            True,
        )
        payload = json.loads(str(kwargs["input"]))
        calls.append((argv, payload, env))
        result = (
            ITEM
            if argv[4] == "graphql"
            else {"number": 7, "id": 123, "node_id": "ISSUE"}
        )
        if argv[4] == "/repos/example/demo":
            result = {"full_name": "example/demo", "visibility": "public"}
        return subprocess.CompletedProcess(argv, 0, json.dumps(result))

    monkeypatch.setattr(issue_client.subprocess, "run", run)
    create_demo()
    cw.add_comment(REF, "Comment")
    cw.close_issue(REF, "completed")
    cw.link_sub_issue(REF, REF)
    cw.add_to_project(REF, "PROJECT")
    assert calls[0][:2] == (
        ["gh", "api", "--method", "GET", "/repos/example/demo"],
        None,
    )
    assert calls[0][2] is None
    assert calls[1][:2] == (
        ["gh", "api", "--method", "POST", "/repos/example/demo/issues", "--input", "-"],
        {"title": "Title", "body": "Body", "type": "Task", "labels": []},
    )
    assert calls[1][2] is not None
    assert calls[1][2]["GH_TOKEN"] == app_cred
    assert "GITHUB_TOKEN" not in calls[1][2]
    assert (["gh", "api", "--method", "GET", REF.path], None, None) in calls
    assert calls[-1][1] == {
        "query": cw.ADD_ITEM,
        "variables": {"project": "PROJECT", "content": "ISSUE"},
    }
    assert calls[-1][2] is not None
    assert calls[-1][2]["GH_TOKEN"] == project_cred
    assert token_requests == [("example/demo", False)] * 4 + [("example/demo", True)]

    client = issue_client.GhClient()
    client.rest("POST", "/repos/example/demo/issues", {"title": "Cached"})
    client.rest("POST", "/repos/example/demo/issues", {"title": "Cached 2"})
    client.graphql("query { viewer { login } }", {})
    assert len(token_requests) == 6
    assert calls[-1][2] is None
    with pytest.raises(cw.Refused, match="cannot determine repository"):
        client.rest("POST", "other/path", {})

    monkeypatch.delenv("TBHBDEV_AUDIT_LOG")
    monkeypatch.setenv("HOME", str(tmp_path))
    cw.add_comment(REF, "Default audit")
    assert (tmp_path / ".local/state/tbhb/content-audit.jsonl").is_file()


def test_writes_fail_without_issues_app_and_reads_still_work(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    calls: list[list[str]] = []

    def run(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[str]:
        calls.append(argv)
        data: cw.Json = {"number": 7, "id": 123, "node_id": "ISSUE", "body": ""}
        if argv[4] == "/repos/example/demo":
            data = {"full_name": "example/demo", "visibility": "public"}
        return subprocess.CompletedProcess(argv, 0, json.dumps(data))

    monkeypatch.setattr(issue_client.subprocess, "run", run)
    monkeypatch.setattr(
        issue_client.agent_credentials.agent_settings,
        "load",
        lambda: (_ for _ in ()).throw(
            agent_credentials.userconfig.ConfigError("no config")
        ),
    )
    assert (
        cw.GhClient().rest("GET", "/repos/example/demo")["full_name"] == "example/demo"
    )
    assert create_demo(dry_run=True) == {
        "title": "Title",
        "body": "Body",
        "type": "Task",
        "labels": [],
    }
    calls.clear()
    with pytest.raises(cw.Refused, match="no config"):
        create_demo()
    assert calls == [["gh", "api", "--method", "GET", "/repos/example/demo"]]
    assert not (tmp_path / "audit.jsonl").exists()


def test_failed_writes(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    def fake_token(*_args: object, **_kwargs: object) -> str:
        return "app-cred"

    monkeypatch.setattr(
        issue_client.agent_credentials, "issues_write_token", fake_token
    )

    def failed(*_args: object, **_kwargs: object) -> subprocess.CompletedProcess[str]:
        raise subprocess.CalledProcessError(1, "gh")

    monkeypatch.setattr(issue_client.subprocess, "run", failed)
    with pytest.raises(subprocess.CalledProcessError):
        cw.close_issue(REF, "completed", comment="Accepted scan")
    assert not (tmp_path / "audit.jsonl").exists()

    def graph_error(
        argv: list[str], **_kwargs: object
    ) -> subprocess.CompletedProcess[str]:
        result = (
            {"errors": [{"message": "failed"}]}
            if argv[4] == "graphql"
            else {"node_id": "ISSUE"}
        )
        return subprocess.CompletedProcess(argv, 0, json.dumps(result))

    monkeypatch.setattr(issue_client.subprocess, "run", graph_error)
    with pytest.raises(RuntimeError, match="GitHub GraphQL write failed"):
        cw.add_to_project(REF, "PROJECT")
    assert not (tmp_path / "audit.jsonl").exists()
