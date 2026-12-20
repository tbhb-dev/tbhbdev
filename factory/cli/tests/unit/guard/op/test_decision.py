# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise account validation for shell and generated argument lists."""

import json
from datetime import datetime
from pathlib import Path

import pytest

from tbhbdev.guard.op import decision as guard
from tbhbdev.guard.op.shell_calls import shell_calls

ACCOUNT = "example.1password.com"
TOKENS = [guard.SERVICE_TOKEN, "OP_CONNECT_HOST", "OP_CONNECT_TOKEN"]


@pytest.fixture(autouse=True)
def no_tokens(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    for name in TOKENS:
        monkeypatch.delenv(name, raising=False)


@pytest.mark.parametrize(
    "flags",
    [
        "--account wrong",
        f"--account {ACCOUNT} --account wrong",
        "--account",
        "--account=",
    ],
)
def test_wrong(flags: str) -> None:
    assert any(
        not guard.allowed(words, ACCOUNT) for words in shell_calls("op read x " + flags)
    )


def test_wrong_account_with_equals() -> None:
    assert not guard.valid_account(
        ["op", "--account=wrong=example.1password.com"], ACCOUNT
    )


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["op"], False),
        (["op", "--account", ACCOUNT], True),
        (["op", f"--account={ACCOUNT}"], True),
        (["op", "--account"], False),
        (["op", "--account", "wrong"], False),
        (["op", "--account=wrong"], False),
        (["op", "--account", ACCOUNT, "--account", "wrong"], False),
        (["op", "--account", ACCOUNT, f"--account={ACCOUNT}"], True),
        (["--account=/dir/op"], False),
    ],
)
def test_account_values(words: list[str], expected: bool) -> None:
    assert guard.valid_account(words, ACCOUNT) is expected


@pytest.mark.parametrize(
    ("words", "expected"),
    [
        (["op"], False),
        (["op", "read", "ref"], False),
        (["op", "--account", "expr"], True),
        (["op", "--account=expr"], True),
        (["op", "--accounts"], False),
        (["--account=/dir/op"], False),
    ],
)
def test_argv_flags(words: list[str], expected: bool) -> None:
    assert guard.argv_account(guard.Argv(words)) is expected


def test_message_names_its_rule(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(guard.SERVICE_TOKEN, "t")
    assert guard.message("op read x", "").rule == "op-account-unset"
    assert guard.message("op read x", ACCOUNT).rule == "op-account-flag"


def test_guard_op_refuses_app_path(monkeypatch: pytest.MonkeyPatch) -> None:
    words = ["op", "read", "x", "--account", ACCOUNT]
    assert not guard.allowed(words, ACCOUNT)
    assert not guard.allowed(guard.Argv(words), ACCOUNT)
    refusal = guard.message("op read x", ACCOUNT)
    assert "1Password app" in refusal
    assert refusal.rule == "op-token-required"
    monkeypatch.setenv("OP_CONNECT_HOST", "https://connect.example")
    assert not guard.allowed(words, ACCOUNT)


@pytest.mark.parametrize(
    "env",
    [
        {guard.SERVICE_TOKEN: "t"},
        {"OP_CONNECT_HOST": "https://connect.example", "OP_CONNECT_TOKEN": "t"},
    ],
)
def test_guard_op_allows_token_paths(
    monkeypatch: pytest.MonkeyPatch, env: dict[str, str]
) -> None:
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    assert guard.allowed(["op", "--account", ACCOUNT], ACCOUNT)
    assert not guard.allowed(["op", "--account", "wrong"], ACCOUNT)


@pytest.mark.parametrize(
    "args",
    [
        "connect token delete t --server srv",
        "connect token edit t --name new",
        "connect token list",
        "connect vault grant --server srv --vault host-a",
        "connect vault revoke --vault=afakt-a --server srv",
        "connect server list --format json",
        "connect server get srv",
        "vault user grant --user joe --vault github-x --permissions view_items",
        "vault user revoke --vault ops-x --user joe",
        "vault user list host-x",
        "vault group grant --vault=afakt-x --group g",
        "vault group revoke --group g --vault github-x",
        "vault group list ops-x",
        "vault create host-x --description example",
        "vault get --format=json github-x",
        "vault list",
        "item create --vault afakt-x --category login password=hidden",
        "item edit x --vault=ops-x --generate-password",
        "item get x --vault host-x",
        "item get x --vault github-x --fields=type=reference",
        "item list --vault host-x",
    ],
)
def test_app_admin(args: str, tmp_path: Path) -> None:
    if args.startswith("item "):
        args += " --format human-readable"
    words = next(shell_calls(f"op --account={ACCOUNT} {args}"))
    assert guard.allowed(words, ACCOUNT)
    assert guard.allowed(guard.Argv(words), ACCOUNT)
    assert len((tmp_path / LOG).read_text().splitlines()) == 2


LOG = ".local/state/tbhb/guard/op-admin.jsonl"


@pytest.mark.parametrize(
    "args",
    [
        "read ref",
        "inject",
        "run -- env",
        "signin",
        "connect",
        "vault",
        "connect token get t",
        "connect server create srv",
        "connect vault list",
        "connect token edit t --vault host-a,r",
        "connect token edit t --vault host-a,Private",
        "connect vault grant --vault Private",
        "connect vault revoke",
        "vault create Private",
        "vault get Private --vault host-a",
        "vault get host-a Private",
        "vault list Private",
        "vault delete host-a",
        "vault user grant --user joe",
        "vault user revoke --vault Personal",
        "vault group list Private",
        "vault group grant --vault host-a --vault Other",
        "item create --title host-x",
        "item edit x --vault=Private",
        "item get x --vault host-a --vault Private",
        "item list --vault",
        "item delete x --vault host-x",
        "item get x --vault host-x $flags",
        "item get x --vault host-x --reveal",
        "item edit x --vault host-x --reveal=true",
        "vault list --reveal",
        "item get x --vault host-x --fields password",
        "item get x --vault host-x --fields=type=reference,password",
        "item get x --vault host-x --fields=type=reference --fields label=password",
        "item get x --vault host-x --otp",
        "item get x --vault host-x --format=json",
        "item get x --vault host-x --share-link",
        "item get x --vault host-$name",
        "item get x --title --vault host-x",
        "item get x --vault host-x --",
    ],
)
def test_app_refusals(args: str, tmp_path: Path) -> None:
    words = ["op", *args.split(), "--account", ACCOUNT]
    if args.startswith("item "):
        words.append("--format=human-readable")
    assert not guard.allowed(words, ACCOUNT)
    assert not guard.allowed(guard.Argv(words), ACCOUNT)
    assert not (tmp_path / LOG).exists()


@pytest.mark.parametrize(
    "flags", ["", "--account expr", f"--account={ACCOUNT} --account=wrong", "--account"]
)
def test_app_account(flags: str) -> None:
    words = ["op", "vault", "list", *flags.split()]
    assert not guard.allowed(words, ACCOUNT)
    assert not guard.allowed(guard.Argv(words), ACCOUNT)
    assert not guard.allowed(["op", "vault", "list", "--account="], "")


def test_audit_redaction(tmp_path: Path) -> None:
    words = [
        "op",
        "item",
        "create",
        "--account",
        ACCOUNT,
        "--format=human-readable",
        "--vault=host-x",
        "--title",
        "private",
        "password=secret\nline",
    ]
    assert guard.allowed(words, ACCOUNT)
    entry = json.loads((tmp_path / LOG).read_text())
    assert datetime.fromisoformat(entry["time"]).tzinfo
    assert entry["cwd"] == str(Path.cwd())
    assert entry["argv"] == [
        "op",
        "item",
        "create",
        "--account",
        "<redacted>",
        "--format=<redacted>",
        "--vault=<redacted>",
        "--title",
        "<redacted>",
        "<redacted>",
    ]


def test_app_audit_failure(tmp_path: Path) -> None:
    (tmp_path / ".local").touch()
    assert not guard.allowed(["op", "vault", "list", "--account", ACCOUNT], ACCOUNT)


@pytest.mark.parametrize(
    "prefix", ["", "OP_FORMAT=json ", "env OP_FORMAT=json ", "export OP_FORMAT=json; "]
)
@pytest.mark.parametrize("action", ["get", "edit", "create", "list"])
def test_item_requires_explicit_format(prefix: str, action: str) -> None:
    command = f"{prefix}op item {action} --vault host-a --account {ACCOUNT}"
    assert not guard.allowed(next(shell_calls(command)), ACCOUNT)
    words = next(shell_calls(command + " --format human-readable"))
    assert guard.allowed(words, ACCOUNT) == (prefix in {"", "export OP_FORMAT=json; "})


@pytest.mark.parametrize("suffix", ["", " > token", " | cat"])
def test_token_creation_refused(suffix: str, tmp_path: Path) -> None:
    command = f"op connect token create t --account {ACCOUNT} --vault host-a,r"
    assert not guard.allowed(next(shell_calls(command + suffix)), ACCOUNT)
    assert not (tmp_path / LOG).exists()
