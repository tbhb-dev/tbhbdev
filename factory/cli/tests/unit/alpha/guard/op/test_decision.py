# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise account validation for shell and generated argument lists."""

import pytest

from tbhbdev.alpha.guard.op import decision as guard
from tbhbdev.alpha.guard.op.shell_calls import shell_calls

ACCOUNT = "example.1password.com"
TOKENS = [guard.SERVICE_TOKEN, "OP_CONNECT_HOST", "OP_CONNECT_TOKEN"]


@pytest.fixture(autouse=True)
def no_tokens(monkeypatch: pytest.MonkeyPatch) -> None:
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
