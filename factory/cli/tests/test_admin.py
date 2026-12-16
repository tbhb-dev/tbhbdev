"""CLI parsing and selected-secret repository workflow with stubbed calls."""

import base64
import io
import json
import sys
from dataclasses import replace
lazy from pathlib import Path

import httpx2
import pytest

from tbhbdev import secrets
from tbhbdev.admin import command as admin
from tbhbdev.admin.audit import RefusedError
from tbhbdev.gh_app import args as gh_app_args
from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures import admin_request
lazy from tbhbdev.admin import request
lazy from tbhbdev.testing.fixtures.admin_request import Fake

fake = admin_request.fake
RULESET = "/repos/tbhb-dev/tbhbdev/rulesets/28092610"
UPDATE_RULESET = ["call", "PUT", RULESET, "--reason", "test", "--json", "-"]


@pytest.fixture
def ruleset_update() -> tuple[dict[str, object], dict[str, object]]:
    thread_resolution = "required_review_thread_resolution"
    body: dict[str, object] = {
        "name": "main",
        "target": "branch",
        "enforcement": "active",
        "conditions": {},
        "bypass_actors": [],
        "rules": [{"type": "pull_request", "parameters": {thread_resolution: False}}],
    }
    current = {
        **body,
        "source": "tbhb-dev/tbhbdev",
        "source_type": "Repository",
        "id": 28092610,
        "rules": [{"type": "pull_request", "parameters": {thread_resolution: True}}],
    }
    return current, body


def audit_entries(fake: Fake) -> list[dict[str, object]]:
    audit = fake.runtime.audit.directory / "calls.jsonl"
    return read_jsonl(audit)


def ruleset_writes(fake: Fake) -> list[dict[str, object]]:
    return [row for row in audit_entries(fake) if row["method"] == "PUT"]


def test_approved_ruleset_call(
    fake: Fake,
    ruleset_update: tuple[dict[str, object], dict[str, object]],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    current, body = ruleset_update
    fake.by_method["GET"] = httpx2.Response(200, json=current)
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(body)))
    assert admin.main(UPDATE_RULESET, "admin", runtime=fake.runtime) == 0
    calls = [req for req in fake.requests if req.url.path == RULESET]
    assert [req.method for req in calls] == ["GET", "PUT"]
    assert json.loads(fake.requests[1].content)["permissions"] == {
        "administration": "write"
    }
    assert json.loads(calls[-1].content) == body
    writes = ruleset_writes(fake)
    assert [row["phase"] for row in writes] == ["before", "after"]
    for row in writes:
        assert row["decision"] == "allow"
        assert row["approval_decisions"] == [
            "2026-11-27-merge-does-not-require-resolved-threads",
        ]


@pytest.mark.parametrize(
    "attempt", ["refuse", "dry-run", "empty", "unreadable", "redacted", "http", "call"]
)
def test_ruleset_call_refusal(
    fake: Fake,
    ruleset_update: tuple[dict[str, object], dict[str, object]],
    attempt: str,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    current, body = ruleset_update
    if attempt == "redacted":
        current["name"] = "eyJ.sample.value"
        body["name"] = "[redacted]"
    fake.by_method["GET"] = (
        httpx2.Response(200, text="malformed")
        if attempt == "unreadable"
        else httpx2.Response(404 if attempt == "http" else 200, json=current)
    )
    fake.failure = "call" if attempt == "call" else ""
    args = UPDATE_RULESET.copy()
    if attempt == "refuse":
        body["name"] = "other"
    if attempt == "empty":

        def missing_approval_directory(_package: str) -> Path:
            return fake.runtime.marker.parent

        monkeypatch.setattr(request, "files", missing_approval_directory)
    if attempt == "dry-run":
        args.append("--dry-run")
    monkeypatch.setattr(sys, "stdin", io.StringIO(json.dumps(body)))
    assert admin.main(args, "admin", runtime=fake.runtime) == 3
    assert capsys.readouterr().err == "protection_weakening\n"
    methods = [req.method for req in fake.requests if req.url.path == RULESET]
    assert methods == ([] if attempt in {"empty", "dry-run"} else ["GET"])
    assert [row["decision"] for row in ruleset_writes(fake)] == ["refuse"]


@pytest.mark.parametrize(
    ("argv", "status", "output"),
    [
        (["--help"], 0, "out"),
        ([], 2, "err"),
        (["call", "GET", "/repos/tbhb-dev/widget"], 2, "err"),
        (["secret-repos", "remove"], 2, "err"),
    ],
)
def test_usage(
    argv: list[str], status: int, output: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert admin.main(argv, "admin") == status
    captured = capsys.readouterr()
    assert getattr(captured, output) == admin.USAGE.format(prog="admin")


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["--reason", " "], "reason_required"),
        (["--reason", "test", "--vault", "../vault"], "invalid_setting"),
    ],
)
def test_invalid_options(
    fake: Fake, args: list[str], code: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert (
        admin.main(
            ["call", "GET", "/repos/tbhb-dev/widget", *args],
            "admin",
            runtime=fake.runtime,
        )
        == 3
    )
    assert capsys.readouterr() == ("", f"{code}\n")
    assert fake.reads == fake.requests == []


def test_default_runtime_dispatch(fake: Fake, monkeypatch: pytest.MonkeyPatch) -> None:
    runtime = replace(fake.runtime, settings=request.Settings())
    monkeypatch.setattr(admin, "default_runtime", lambda: runtime)
    fake.reply = httpx2.Response(404, text="missing")
    assert (
        admin.main(
            ["call", "GET", "/repos/tbhb-dev/widget", "--reason", "test"], "admin"
        )
        == 1
    )
    assert fake.reads == ["op://vault-admin/item-admin/private_key"]


@pytest.mark.parametrize(
    ("config", "flags", "reference"),
    [
        (True, ["--vault", "vault-override"], "vault-override/item-admin"),
        (True, ["--item", "item-override"], "vault-admin/item-override"),
        (
            False,
            ["--vault", "vault-admin", "--item", "item-admin"],
            "vault-admin/item-admin",
        ),
    ],
)
def test_credential_flags(
    fake: Fake, config_file: Path, config: bool, flags: list[str], reference: str
) -> None:
    if not config:
        config_file.unlink()
    assert (
        admin.main(
            ["call", "GET", "/repos/tbhb-dev/widget", "--reason", "test", *flags],
            "admin",
            runtime=fake.runtime,
        )
        == 0
    )
    assert fake.reads == [f"op://{reference}/private_key"]


@pytest.mark.parametrize(
    ("flags", "missing"), [([], "vault"), (["--vault", "vault-admin"], "item")]
)
def test_missing_credential_settings(
    fake: Fake,
    config_file: Path,
    flags: list[str],
    missing: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_file.unlink()
    assert (
        admin.main(
            ["call", "GET", "/repos/tbhb-dev/widget", "--reason", "test", *flags],
            "admin",
            runtime=fake.runtime,
        )
        == 3
    )
    assert capsys.readouterr() == (
        "",
        f"Set --{missing} or [admin] {missing} in {config_file}.\n",
    )
    assert fake.stores == fake.reads == fake.requests == []


@pytest.mark.parametrize("source", ["-", "file", "missing", "invalid"])
def test_body_input(
    source: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "body.json"
    if source == "-":
        monkeypatch.setattr(sys, "stdin", io.StringIO('{"example": true}'))
        assert admin.body_from("-") == {"example": True}
    elif source == "file":
        path.write_text('{"example": true}')
        assert admin.body_from(str(path)) == {"example": True}
    else:
        if source == "invalid":
            path.write_text("invalid")
        with pytest.raises(RefusedError, match=r"^invalid_body$"):
            admin.body_from(str(path))


def selected_transport(
    fake: Fake, replies: dict[str, httpx2.Response]
) -> request.Runtime:
    original = fake.runtime.env.transport
    assert original is not None

    def transport(req: httpx2.Request) -> httpx2.Response:
        if req.url.path in replies:
            fake.reply = replies[req.url.path]
        return original.handle_request(req)

    return replace(
        fake.runtime,
        env=replace(fake.runtime.env, transport=httpx2.MockTransport(transport)),
    )


def test_secret_repos_add(fake: Fake) -> None:
    runtime = selected_transport(
        fake,
        {
            "/orgs/tbhb-dev/actions/secrets/build": httpx2.Response(
                200, json={"visibility": "selected"}
            ),
            "/repos/tbhb-dev/widget": httpx2.Response(200, json={"id": 1}),
            "/repos/tbhb-dev/other": httpx2.Response(200, json={"id": 9}),
            "/orgs/tbhb-dev/actions/secrets/build/repositories/1": httpx2.Response(204),
            "/orgs/tbhb-dev/actions/secrets/build/repositories/9": httpx2.Response(204),
        },
    )
    assert (
        admin.main(
            [
                "secret-repos",
                "add",
                "--org",
                "tbhb-dev",
                "--secret",
                "build",
                "widget",
                "tbhb-dev/other",
            ],
            "admin",
            runtime=runtime,
        )
        == 0
    )
    assert [(r.method, r.url.path) for r in fake.requests[2::3]] == [
        ("GET", "/orgs/tbhb-dev/actions/secrets/build"),
        ("GET", "/repos/tbhb-dev/widget"),
        ("PUT", "/orgs/tbhb-dev/actions/secrets/build/repositories/1"),
        ("GET", "/repos/tbhb-dev/other"),
        ("PUT", "/orgs/tbhb-dev/actions/secrets/build/repositories/9"),
    ]
    entries = read_jsonl(runtime.audit.directory / "calls.jsonl")
    assert len(entries) == 10
    assert all(
        entry["reason"] == "add repositories to selected secret" for entry in entries
    )


@pytest.mark.parametrize(
    ("payload", "status"),
    [
        ({"visibility": "all"}, 200),
        ({"visibility": "private"}, 200),
        ({}, 200),
        ([], 200),
        ({}, 404),
        ("invalid", 200),
    ],
)
def test_secret_visibility_refused(
    fake: Fake, payload: object, status: int, capsys: pytest.CaptureFixture[str]
) -> None:
    fake.reply = httpx2.Response(
        status, text=payload if isinstance(payload, str) else json.dumps(payload)
    )
    assert (
        admin.main(
            ["secret-repos", "add", "--org", "tbhb-dev", "--secret", "build", "widget"],
            "admin",
            runtime=fake.runtime,
        )
        == 3
    )
    assert len(fake.requests) == 3
    code = (
        "secret_not_selected"
        if isinstance(payload, dict) and status == 200
        else "invalid_response"
    )
    assert capsys.readouterr() == ("", f"{code}\n")


@pytest.mark.parametrize(
    "case",
    [
        ("other/widget", 8, 204, "repository_mismatch"),
        ("../widget", 8, 204, "repository_mismatch"),
        ("tbhb-dev/a/b", 8, 204, "repository_mismatch"),
        ("widget", None, 204, "invalid_response"),
        ("widget", True, 204, "invalid_response"),
        ("widget", 0, 204, "invalid_response"),
        ("widget", -1, 204, "invalid_response"),
        ("widget", 8, 403, "request_failed"),
    ],
)
def test_repository_selection_errors(
    fake: Fake,
    case: tuple[str, object, int, str],
    capsys: pytest.CaptureFixture[str],
) -> None:
    repo, ident, status, code = case
    runtime = selected_transport(
        fake,
        {
            "/orgs/tbhb-dev/actions/secrets/build": httpx2.Response(
                200, json={"visibility": "selected"}
            ),
            "/repos/tbhb-dev/widget": httpx2.Response(200, json={"id": ident}),
            "/orgs/tbhb-dev/actions/secrets/build/repositories/1": httpx2.Response(
                status
            ),
        },
    )
    assert (
        admin.main(
            ["secret-repos", "add", "--org", "tbhb-dev", "--secret", "build", repo],
            "admin",
            runtime=runtime,
        )
        == 3
    )
    assert capsys.readouterr() == ("", f"{code}\n")


def test_invalid_org(fake: Fake, capsys: pytest.CaptureFixture[str]) -> None:
    assert (
        admin.main(
            [
                "secret-repos",
                "add",
                "--org",
                "../tbhb-dev",
                "--secret",
                "build",
                "widget",
            ],
            "admin",
            runtime=fake.runtime,
        )
        == 3
    )
    assert capsys.readouterr() == ("", "ambiguous_path\n")
    assert fake.requests == fake.reads == []


def test_parser_contract() -> None:
    parser = admin.parser()
    direct = parser.parse_args(
        ["call", "PUT", "/repos/tbhb-dev/widget", "--reason", "test", "--dry-run"]
    )
    assert vars(direct) == {
        "command": "call",
        "method": "PUT",
        "path": "/repos/tbhb-dev/widget",
        "json": None,
        "reason": "test",
        "dry_run": True,
        "app": request.Settings.app,
        "item": None,
        "vault": None,
        "app_id": "5733271",
    }
    selected = parser.parse_args(
        ["secret-repos", "add", "--org", "tbhb-dev", "--secret", "build", "widget"]
    )
    assert vars(selected) == {
        "command": "secret-repos",
        "action": "add",
        "org": "tbhb-dev",
        "secret": "build",
        "repos": ["widget"],
        "reason": "add repositories to selected secret",
        "app": request.Settings.app,
        "item": None,
        "vault": None,
        "app_id": "5733271",
    }


@pytest.mark.parametrize(
    "argv",
    [
        ["secret-repos", "add", "--secret", "build", "widget"],
        ["secret-repos", "add", "--org", "tbhb-dev", "widget"],
        ["secret-repos", "remove", "--org", "tbhb-dev", "--secret", "build", "widget"],
    ],
)
def test_required_secret_arguments(argv: list[str]) -> None:
    with pytest.raises(gh_app_args.UsageError):
        admin.parser().parse_args(argv)


def test_custom_settings_and_dry_run(
    fake: Fake, capsys: pytest.CaptureFixture[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    seen: list[tuple[request.Settings, str, str, object, str, bool]] = []

    def called(  # noqa: PLR0913  # One-call API seam.
        runtime: request.Runtime,
        method: str,
        path: str,
        body: object,
        reason: str,
        *,
        dry_run: bool = False,
    ) -> tuple[int, str]:
        seen.append((runtime.settings, method, path, body, reason, dry_run))
        return 400, "bad request"

    monkeypatch.setattr(admin, "call", called)
    assert (
        admin.main(
            [
                "call",
                "POST",
                "/repos/tbhb-dev/widget/pulls",
                "--reason",
                "maintenance",
                "--dry-run",
                "--app",
                "other-app",
                "--item",
                "other-item",
                "--vault",
                "other-vault",
                "--app-id",
                "42",
            ],
            "admin",
            runtime=fake.runtime,
        )
        == 1
    )
    assert seen == [
        (
            request.Settings("other-app", "other-item", "other-vault", "42"),
            "POST",
            "/repos/tbhb-dev/widget/pulls",
            None,
            "maintenance",
            True,
        )
    ]
    assert capsys.readouterr() == ("bad request", "")


def archive_argv(tmp_path: Path, reason: str, *extra: str) -> list[str]:
    body = tmp_path / "archive.json"
    body.write_text('{"archived": true}')
    return [
        "call",
        "PATCH",
        "/repos/tbhb-dev/gadget",
        "--json",
        str(body),
        "--reason",
        reason,
        *extra,
    ]


def test_archive_command_respects_protected_repositories(
    fake: Fake,
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_file.write_text(
        '[admin]\nvault = "vault-admin"\nitem = "item-admin"\n'
        'protected_repositories = ["TBHB-DEV/Gadget"]\n'
    )
    for extra in ((), ("--dry-run",)):
        argv = archive_argv(tmp_path, "decision-ref", *extra)
        assert admin.main(argv, "admin", runtime=fake.runtime) == 3
        assert capsys.readouterr() == ("", "repository_removal\n")
    assert fake.reads == fake.requests == []


def test_archive_command_allowed_and_audited(
    fake: Fake, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = archive_argv(tmp_path, "2026-11-27-archive-gadget")
    assert admin.main(argv, "admin", runtime=fake.runtime) == 0
    assert capsys.readouterr() == ('{"ok":true}', "")
    assert fake.requests[-1].method == "PATCH"
    assert fake.requests[-1].url.path == "/repos/tbhb-dev/gadget"
    assert fake.requests[-1].content == b'{"archived":true}'
    entries = audit_entries(fake)
    assert [(e["phase"], e["decision"], e["reason"]) for e in entries] == [
        ("before", "allow", "2026-11-27-archive-gadget"),
        ("after", "allow", "2026-11-27-archive-gadget"),
    ]


def test_empty_protected_repositories_allows_archive(
    fake: Fake,
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    config_file.write_text(
        '[admin]\nvault = "vault-admin"\nitem = "item-admin"\n'
        "protected_repositories = []\n"
    )
    argv = archive_argv(tmp_path, "empty-protected-list")
    assert admin.main(argv, "admin", runtime=fake.runtime) == 0
    assert capsys.readouterr() == ('{"ok":true}', "")
    assert fake.requests[-1].method == "PATCH"
    assert fake.requests[-1].url.path == "/repos/tbhb-dev/gadget"
    assert fake.requests[-1].content == b'{"archived":true}'


@pytest.mark.parametrize(
    "case",
    [
        ("DELETE", "/repos/tbhb-dev/gadget", None),
        ("POST", "/repos/tbhb-dev/gadget/transfer", {"new_owner": "other"}),
        ("PATCH", "/repos/tbhb-dev/gadget", {"archived": False}),
        ("PATCH", "/repos/tbhb-dev/gadget", {"archived": True, "description": "x"}),
        ("PATCH", "/repos/tbhb-dev/tbhbdev", {"archived": True}),
    ],
)
def test_empty_protected_repositories_still_refuses_other_removals(
    fake: Fake,
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, str, dict[str, object] | None],
) -> None:
    method, path, payload = case
    config_file.write_text(
        '[admin]\nvault = "vault-admin"\nitem = "item-admin"\n'
        "protected_repositories = []\n"
    )
    argv = ["call", method, path, "--reason", "empty-protected-list"]
    if payload is not None:
        body = tmp_path / "body.json"
        body.write_text(json.dumps(payload))
        argv.extend(["--json", str(body)])
    assert admin.main(argv, "admin", runtime=fake.runtime) == 3
    assert capsys.readouterr() == ("", "repository_removal\n")
    assert fake.reads == fake.requests == []


@pytest.mark.parametrize(
    "case",
    [
        (
            (
                '[admin]\nvault = "vault-admin"\nitem = "item-admin"\n'
                'protected_repositories = "tbhb-dev/gadget"\n'
            ),
            [],
        ),
        (
            (
                '[admin]\nvault = "vault-admin"\nitem = "item-admin"\n'
                'protected_repositories = [""]\n'
            ),
            [],
        ),
        (
            (
                '[admin]\nvault = "vault-admin"\nitem = "item-admin"\n'
                "protected_repositories = [1]\n"
            ),
            [],
        ),
        ("not valid toml = [\n", ["--vault", "vault-admin", "--item", "item-admin"]),
    ],
)
def test_malformed_config_refuses_archive_only(
    fake: Fake,
    config_file: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    case: tuple[str, list[str]],
) -> None:
    text, flags = case
    config_file.write_text(text)
    archive = archive_argv(tmp_path, "test", *flags)
    assert admin.main(archive, "admin", runtime=fake.runtime) == 3
    assert capsys.readouterr() == ("", "repository_removal\n")
    assert fake.reads == fake.requests == []
    read = ["call", "GET", "/repos/tbhb-dev/gadget", "--reason", "test", *flags]
    assert admin.main(read, "admin", runtime=fake.runtime) == 0
    assert capsys.readouterr() == ('{"ok":true}', "")
    assert fake.requests[-1].method == "GET"


REPO = "tbhb-dev/widget"
BASE = f"/repos/{REPO}"
ENVIRONMENT = f"{BASE}/environments/release"
PLAINTEXT = "hunter2-plaintext"
REFERENCE = "op://vault/item/field"
PUBLIC_KEY = base64.b64encode(bytes(range(1, 33))).decode()


def api_calls(fake: Fake) -> list[tuple[str, str]]:
    return [
        (req.method, req.url.path)
        for req in fake.requests
        if not req.url.path.endswith(("/installation", "/access_tokens"))
    ]


def run(fake: Fake, *argv: str) -> int:
    return admin.main(argv, "admin", runtime=fake.runtime)


def test_environment_is_created_with_one_put(fake: Fake) -> None:
    release = "/repos/tbhb-dev/tbhbdev/environments/go-module-release"
    fake.by_method["GET"] = httpx2.Response(404, json={})
    assert run(fake, "environment", "tbhb-dev/tbhbdev", "go-module-release") == 0
    assert api_calls(fake) == [
        ("GET", release),
        ("PUT", release),
        ("POST", f"{release}/deployment-branch-policies"),
    ]


def test_environment_refuses_unprotected_names(fake: Fake) -> None:
    assert run(fake, "environment", REPO, "scratch") == 3
    assert fake.requests == []


@pytest.mark.parametrize(
    ("env", "base"),
    [(None, f"{BASE}/actions/variables"), ("release", f"{ENVIRONMENT}/variables")],
)
@pytest.mark.parametrize("exists", [True, False])
def test_variable_updates_or_creates(
    fake: Fake, env: str | None, base: str, *, exists: bool
) -> None:
    fake.by_method["PATCH"] = httpx2.Response(204 if exists else 404, json={})
    fake.by_method["POST"] = httpx2.Response(201, json={})
    argv = ["variable", REPO, "NAME", "value", *(["--env", env] if env else [])]
    assert run(fake, *argv) == 0
    expected = [("PATCH", f"{base}/NAME")]
    assert api_calls(fake) == expected + ([] if exists else [("POST", base)])
    sent = json.loads(fake.requests[-1].content)
    assert sent == {"name": "NAME", "value": "value"}


@pytest.fixture
def seal_fake(fake: Fake) -> Fake:
    class Reader:
        def read(self, ref: str, /) -> str:
            return PLAINTEXT if ref == REFERENCE else fake.key

    env = replace(fake.runtime.env, store=Reader)
    fake.runtime = replace(fake.runtime, env=env)
    fake.by_path[("GET", f"{ENVIRONMENT}/secrets/public-key")] = httpx2.Response(
        200, json={"key_id": "k1", "key": PUBLIC_KEY}
    )
    fake.by_method["PUT"] = httpx2.Response(201, json={})
    return fake


def test_secret_is_sealed_and_never_printed(
    seal_fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", REFERENCE]
    assert run(seal_fake, *argv) == 0
    secrets_path = f"{ENVIRONMENT}/secrets"
    assert api_calls(seal_fake) == [
        ("GET", f"{secrets_path}/public-key"),
        ("PUT", f"{secrets_path}/TOKEN"),
    ]
    sent = json.loads(seal_fake.requests[-1].content)
    assert sent["key_id"] == "k1"
    assert len(base64.b64decode(sent["encrypted_value"])) == 32 + 16 + len(PLAINTEXT)
    captured = capsys.readouterr()
    logs = (seal_fake.runtime.audit.directory / "calls.jsonl").read_text()
    for text in (captured.out, captured.err, logs):
        assert PLAINTEXT not in text
    assert all(PLAINTEXT.encode() not in req.content for req in seal_fake.requests)


@pytest.mark.parametrize("source", ["field", "op://vault/item", "op://v/i/f g"])
def test_secret_refuses_a_bad_reference(seal_fake: Fake, source: str) -> None:
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", source]
    assert run(seal_fake, *argv) == 3
    assert seal_fake.requests == []


def test_failed_put_reports_status_only(
    seal_fake: Fake, capsys: pytest.CaptureFixture[str]
) -> None:
    seal_fake.by_method["PUT"] = httpx2.Response(422, json={"message": PLAINTEXT})
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", REFERENCE]
    assert run(seal_fake, *argv) == 3
    assert capsys.readouterr().err == "request_failed (HTTP 422)\n"


@pytest.mark.parametrize(
    "argv",
    [
        ["variable", "not-a-repo", "NAME", "value"],
        ["variable", REPO, "bad/name", "value"],
        ["env-secret", REPO, "release", "bad name", "--from", REFERENCE],
    ],
)
def test_provision_refuses_ambiguous_paths(fake: Fake, argv: list[str]) -> None:
    assert run(fake, *argv) == 3
    assert fake.requests == []


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(200, text="not json"),
        httpx2.Response(200, json={"key_id": "k1"}),
        httpx2.Response(200, json={"key_id": "k1", "key": "!!"}),
        httpx2.Response(200, json={"key_id": "k1", "key": "AAAA"}),
        httpx2.Response(404, json={"key_id": "k1", "key": PUBLIC_KEY}),
    ],
)
def test_secret_refuses_an_invalid_public_key(
    seal_fake: Fake, response: httpx2.Response
) -> None:
    seal_fake.by_path[("GET", f"{ENVIRONMENT}/secrets/public-key")] = response
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", REFERENCE]
    assert run(seal_fake, *argv) == 3
    assert [method for method, _ in api_calls(seal_fake)] == ["GET"]


@pytest.mark.parametrize("fails", [True, False])
def test_secret_refuses_an_unavailable_value(seal_fake: Fake, *, fails: bool) -> None:
    class Reader:
        def read(self, ref: str, /) -> str:
            if ref != REFERENCE:
                return seal_fake.key
            if fails:
                raise secrets.SecretsError(ref)
            return ""

    env = replace(seal_fake.runtime.env, store=Reader)
    seal_fake.runtime = replace(seal_fake.runtime, env=env)
    argv = ["env-secret", REPO, "release", "TOKEN", "--from", REFERENCE]
    assert run(seal_fake, *argv) == 3
    assert [method for method, _ in api_calls(seal_fake)] == ["GET"]
