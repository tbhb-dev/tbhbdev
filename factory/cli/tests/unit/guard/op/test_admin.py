# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Exercise the 1Password administration executable."""

import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from tbhbdev.guard.op import admin

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

ACCOUNT = "example.1password.com"
LOG = ".local/state/tbhb/guard/op-admin.jsonl"


@pytest.fixture(autouse=True)
def setup_admin(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, mocker: MockerFixture
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("OP_FORMAT", "json")
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    (tmp_path / "tbhbdev").mkdir()
    (tmp_path / "tbhbdev/config.toml").write_text(f'[op]\naccount = "{ACCOUNT}"\n')

    def run(argv: list[str], *, check: bool) -> subprocess.CompletedProcess[str]:
        assert (tmp_path / LOG).exists()
        assert argv == ["op", *sys.argv[1:]]
        assert not check
        return subprocess.CompletedProcess(argv, 42)

    mocker.patch.object(subprocess, "run", autospec=True, side_effect=run)


def invoke(args: list[str]) -> int:
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(sys, "argv", ["tbhb-op-admin", *args])
        return admin.main()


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
        "item list --vault host-x",
    ],
)
def test_app_admin(args: str) -> None:
    if args.startswith("item "):
        args += " --format human-readable"
    assert invoke([f"--account={ACCOUNT}", *args.split()]) == 42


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
def test_app_refusals(args: str, tmp_path: Path) -> None:
    words = [*args.split(), "--account", ACCOUNT]
    if args.startswith("item ") and "--format" not in args:
        words.append("--format=human-readable")
    assert invoke(words) == 1
    assert not (tmp_path / LOG).exists()


@pytest.mark.parametrize(
    "flags", ["", "--account expr", f"--account={ACCOUNT} --account=wrong", "--account"]
)
def test_app_account(flags: str) -> None:
    assert invoke(["vault", "list", *flags.split()]) == 1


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


def test_app_audit_failure(tmp_path: Path) -> None:
    (tmp_path / ".local").touch()
    assert invoke(["vault", "list", "--account", ACCOUNT]) == 1


@pytest.mark.parametrize("action", ["get", "edit", "create", "list"])
def test_item_requires_explicit_format(action: str) -> None:
    assert invoke(["item", action, "--vault", "host-a", "--account", ACCOUNT]) == 1
