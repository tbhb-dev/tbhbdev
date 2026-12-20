# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise 1Password guard decisions and administration arguments."""

import io
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.guard.op import admin
from tbhbdev.guard.op import decision as guard
from tbhbdev.guard.op.shell_calls import shell_calls

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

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


LOG = ".local/state/tbhb/guard/op-admin.jsonl"


@pytest.fixture
def setup_admin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OP_FORMAT", "json")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "tbhbdev").mkdir()
    (tmp_path / "tbhbdev/config.toml").write_text(
        f'[op]\naccount = "{ACCOUNT}"\nadmin_email = "agent-admin@example.org"\n'
    )

    root = tmp_path / ".config/op-admin"
    root.mkdir(parents=True, mode=0o700)
    (root / "session").write_text("stored")
    (root / "session").chmod(0o600)
    monkeypatch.setenv("OP_SESSION_agentadmin", "wrong")
    monkeypatch.setenv("OP_BIOMETRIC_UNLOCK_ENABLED", "true")
    for name in TOKENS:
        monkeypatch.setenv(name, "wrong")

    def run(
        argv: list[str], *, env: dict[str, str], **kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        assert (tmp_path / LOG).exists() == (sys.argv[1:] != ["whoami"])
        assert env["OP_SESSION_agentadmin"] == "stored"
        assert env["OP_CONFIG_DIR"] == str(root)
        assert env["OP_BIOMETRIC_UNLOCK_ENABLED"] == "false"
        assert not set(env).intersection([*TOKENS, "OP_FORMAT"])
        assert kwargs["stdin"] == subprocess.DEVNULL
        if argv == [admin.OP, "whoami", "--account", ACCOUNT, "--format=json"]:
            return subprocess.CompletedProcess(
                argv, 0, b'{"email":"agent-admin@example.org"}'
            )
        assert argv == [admin.OP, *sys.argv[1:]]
        return subprocess.CompletedProcess(argv, 42)

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=run)


def invoke(args: list[str]) -> int:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", ["tbhb-op-admin", *args])
        patch.setattr(
            sys, "stdin", io.TextIOWrapper(io.BytesIO("\0".join(args).encode()))
        )
        return admin.authorize()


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
        "vault create host-x --description example --allow-admins-to-manage true",
        "vault create host-x --allow-admins-to-manage=false",
        "vault get --format=json github-x",
        "vault list",
        "item create --vault afakt-x --category login password=hidden",
        "item edit x --vault=ops-x --generate-password field=value",
        r"item edit x --vault host-x key[concealed]=a\b=c[file] note[text]=café",
        "item create --vault host-x site[url]=https://example.org/?q=x",
        "item get x --vault host-x",
        "item list --vault host-x",
    ],
)
@pytest.mark.usefixtures("setup_admin")
def test_app_admin(args: str) -> None:
    if args.startswith("item "):
        args += " --format human-readable"
    assert invoke([*args.split(), f"--account={ACCOUNT}"]) == 42


@pytest.mark.parametrize(
    "args",
    [
        "read ref",
        "inject",
        "run -- env",
        "signin",
        "connect",
        "vault",
        "--dry-run connect --dry-run token --dry-run list item create",
        "--dry-run vault list",
        "item -f list --vault host-x",
        "connect --dry-run token list",
        "connect token --dry-run list",
        "connect token list item create",
        "connect token delete",
        "connect server get srv vault list",
        "vault create host-x --allow-admins-to-manage maybe",
        "item create --vault host-x vault list",
        "item create --vault host-x attachment[file]=private",
        "item edit x --vault host-x attachment[FILE]=private",
        r"item create --vault host-x a\=b[file]=private",
        r"item edit x --vault host-x a\[file\]=private",
        r"item create --vault host-x a\=b[text]=value",
        "item edit x --vault host-x a\uff3bfile\uff3d=private",
        "item create --vault host-x a[f\u0456le]=private",
        "item edit x --vault host-x a[file][text]=private",
        "item create --vault host-x a[unknown]=value",
        "item create --vault host-x --template private",
        "item create --vault host-x --template=private",
        "item edit --vault host-x",
        "item get x --vault host-x vault list",
        "item list --vault host-x item create",
        "connect token get t",
        "connect token create t --vault host-a",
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
        "item get x --vault host-x --fields=type=reference",
        "item get x --vault host-x --reveal",
        "item edit x --vault host-x --reveal=true",
        "vault list --reveal",
        "item get x --vault host-x --fields password",
        "item get x --vault host-x --fields=type=reference,password",
        "item get x --vault host-x --fields=type=reference --fields label=password",
        "item get x --vault host-x --otp",
        "item get x --vault host-x --format=json",
        "item get x --vault host-x --share-link",
        "item get x --vault host-x --format json",
        "item get x --title --vault host-x",
        "item get x --vault host-x --",
    ],
)
@pytest.mark.usefixtures("setup_admin")
def test_app_refusals(args: str, tmp_path: Path) -> None:
    words = [*args.split(), "--account", ACCOUNT]
    if args.startswith("item ") and "--format" not in args:
        words.append("--format=human-readable")
    assert invoke(words) == 1
    assert not (tmp_path / LOG).exists()


@pytest.mark.parametrize(
    "flags", ["", "--account expr", f"--account={ACCOUNT} --account=wrong", "--account"]
)
@pytest.mark.usefixtures("setup_admin")
def test_app_account(flags: str) -> None:
    assert invoke(["vault", "list", *flags.split()]) == 1


@pytest.mark.usefixtures("setup_admin")
def test_audit_redaction(tmp_path: Path) -> None:
    words = ["item", "create", "--account", ACCOUNT, "--format=human-readable"]
    words.extend(["--vault=host-x", "--title", "private", "password=secret\nline"])
    assert invoke(words) == 42
    entry = json.loads((tmp_path / LOG).read_text())
    assert datetime.fromisoformat(entry["time"]).tzinfo
    assert entry["cwd"] == str(Path.cwd())
    assert " ".join(entry["argv"]) == (
        "op item create --account <redacted> --format=<redacted> --vault=<redacted> "
        "--title <redacted> <redacted>"
    )


@pytest.mark.usefixtures("setup_admin")
def test_app_audit_failure(tmp_path: Path) -> None:
    (tmp_path / ".local").touch()
    assert invoke(["vault", "list", "--account", ACCOUNT]) == 1


@pytest.mark.parametrize("action", ["get", "edit", "create", "list"])
@pytest.mark.usefixtures("setup_admin")
def test_item_requires_explicit_format(action: str) -> None:
    assert invoke(["item", action, "--vault", "host-a", "--account", ACCOUNT]) == 1


@pytest.mark.usefixtures("setup_admin")
def test_probe() -> None:
    assert invoke(["whoami"]) == 0
    assert invoke(["whoami", "--account", ACCOUNT]) == 1


@pytest.mark.usefixtures("setup_admin")
@pytest.mark.parametrize(
    "failure", ["missing", "mode", "root", "owner", "empty", "link"]
)
def test_unsafe_session(tmp_path: Path, failure: str, mocker: MockerFixture) -> None:
    session = tmp_path / ".config/op-admin/session"
    match failure:
        case "missing":
            session.unlink()
        case "mode":
            session.chmod(0o644)
        case "root":
            session.parent.chmod(0o755)
        case "owner":
            mocker.patch.object(admin.os, "getuid", autospec=True, return_value=-1)
        case "empty":
            session.write_text("")
        case "link":
            session.rename(session.with_suffix(".old"))
            session.symlink_to(session.with_suffix(".old"))
        case _:
            pytest.fail(f"unknown session failure {failure}")
    assert invoke(["vault", "list", "--account", ACCOUNT]) == 3


@pytest.mark.usefixtures("setup_admin")
@pytest.mark.parametrize(
    ("status", "data"),
    [(3, b""), (0, b"bad"), (0, b'{"email":"operator@example.org"}')],
)
def test_wrong_member(
    status: int, data: bytes, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.stopall()
    run = mocker.patch.object(
        subprocess,
        "run",
        autospec=True,
        return_value=subprocess.CompletedProcess([], status, data),
    )
    assert invoke(["vault", "list", "--account", ACCOUNT]) == 3
    run.assert_called_once()
    assert capsys.readouterr().err.strip() == admin.LAPSE


@pytest.mark.usefixtures("setup_admin")
def test_signin(tmp_path: Path, mocker: MockerFixture) -> None:
    mocker.stopall()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", ["op-admin-signin"])
        check_signin(tmp_path, mocker)


def check_signin(tmp_path: Path, mocker: MockerFixture) -> None:
    tty = mocker.patch.object(sys.stdin, "isatty", autospec=True, return_value=False)
    assert admin.signin() == 1
    tty.return_value = True
    mocker.patch.object(sys.stderr, "isatty", autospec=True, return_value=True)
    root = tmp_path / ".config/op-admin"
    root.chmod(0o755)
    assert admin.signin() == 1
    root.chmod(0o700)
    run = mocker.patch.object(subprocess, "run", autospec=True)
    run.return_value = subprocess.CompletedProcess([], 1, b"")
    assert admin.signin() == 1
    assert (root / "session").read_text() == "stored"
    for verb in ("account", "signin"):
        run.reset_mock()
        run.side_effect = [
            subprocess.CompletedProcess([], 0, b"fresh\n"),
            subprocess.CompletedProcess([], 0, b'{"email":"agent-admin@example.org"}'),
        ]
        assert admin.signin() == 0
        assert run.call_args_list[0].args[0][1] == verb
        assert (root / "session").read_text() == "fresh"
        assert (root / "session").stat().st_mode & 0o777 == 0o600
        (root / "config").touch()


def test_client(mocker: MockerFixture) -> None:
    args = ["vault", "list", "--account", ACCOUNT]
    mocker.patch.object(admin, "sys", autospec=True).argv = ["tbhb-op-admin", *args]
    run = mocker.patch.object(
        subprocess,
        "run",
        autospec=True,
        return_value=subprocess.CompletedProcess([], 3),
    )
    assert admin.main() == 3
    command = "/Users/opadmin/.local/bin/tbhb-op-admin"
    run.assert_called_once_with(
        ["/usr/bin/sudo", "-n", "-H", "-u", "opadmin", "--", command],
        input=b"\0".join(word.encode() for word in args),
        check=False,
    )
