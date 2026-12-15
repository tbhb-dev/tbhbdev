"""Stub executables for the tests of secrets and agent hosts.

conftest.py installs one small launcher per tool on PATH, each calling
`main` here with the tool's name. Every call appends {"tool", "argv"} (and
"stdin" for the tools that read it) to $STUB_DIR/calls.jsonl, and scenario
state sits in $STUB_DIR/state.json. Keychains live under $HOME, which the
tests and the sudo stub point into tmp_path, so nothing touches a real
keychain, 1Password account, host or tailnet.

Each host's accounts are records in the state, which dscl, getent and the
shadow tools share. ACLs are state entries too, keyed by path. The tools that
change accounts, homes or ACLs run only under the sudo stub's root mode and
only on paths in the test's scratch directory, so nothing touches a real
account or ACL either. git and gh keep a clone's state in its `.git` file.
"""

import functools
import json
import os
import shlex
import sys
from pathlib import Path
from typing import NoReturn, cast

from tbhbdev.testing.fixtures.stubtool_host import (
    READS_STDIN,
    chmod,
    dscl,
    fail,
    flag,
    flags,
    getent,
    getfacl,
    gh,
    git,
    host_key,
    id_,
    install,
    load,
    log,
    ls,
    mise,
    obj,
    rows,
    save,
    setfacl,
    shadow,
    stub_dir,
    swift,
    tailscale,
)

ACCOUNT = "example.1password.com"

# ssh and sudo: run the command here.


def ssh(args: list[str]) -> None:
    while args and args[0] in {"-o", "-t"}:
        if args[0] == "-t":
            os.environ["STUB_TTY"] = "1"
        args = args[2:] if args[0] == "-o" else args[1:]
    host, command = args[0], " ".join(args[1:])
    if host in cast("list[str]", load().get("ssh_down", [])):
        fail(f"ssh: connect to host {host}: Network is unreachable", 255)
    os.environ["STUB_HOST"] = host
    home = stub_dir() / "homes" / host / "operator"
    home.mkdir(parents=True, exist_ok=True)
    os.environ["HOME"] = str(home)
    os.execvp("sh", ["sh", "-c", command])  # noqa: S606


def as_root(argv: list[str]) -> NoReturn:
    os.environ["STUB_ROOT"] = "1"
    os.execvp(argv[0], argv)  # noqa: S606


def sudo(args: list[str]) -> None:
    """As the agent with -n -u agent -H, or as root with -n or a password."""
    if args[:4] == ["-n", "-u", "agent", "-H"]:
        home = stub_dir() / "homes" / host_key() / "agent"
        home.mkdir(parents=True, exist_ok=True)
        os.environ["HOME"] = str(home)
        os.environ["STUB_AGENT"] = "1"
        # sudo resets the environment, so the agent has no XDG_CONFIG_HOME.
        os.environ.pop("XDG_CONFIG_HOME", None)
        os.execvp(args[4], args[4:])  # noqa: S606
    state = load()
    if args[:1] == ["-n"]:
        if state.get("sudo_password"):
            fail("sudo: a password is required")
        as_root(args[1:])
    if args[:1] != ["sh"]:
        fail(f"sudo stub: unexpected options {args[:1]}")
    if host_key() != "local" and not os.environ.get("STUB_TTY"):
        fail("sudo: a terminal is required to read the password")
    log("sudo-prompt", [host_key()])
    if state.get("sudo_wrong_password"):
        fail("sudo: 3 incorrect password attempts")
    as_root(args)


# The macOS keychains: one JSON file per keychain under $HOME.


def keychain_file(name: str) -> Path:
    return Path(os.environ["HOME"]) / "Library" / "Keychains" / f"{name}-db"


def read_keychain(name: str) -> dict[str, object]:
    path = keychain_file(name)
    if not path.exists():
        fail(f"security: {name}: The specified keychain could not be found.", 50)
    return obj(json.loads(path.read_text()))


def item_key(args: list[str]) -> str:
    return f"{flag(args, '-s')}/{flag(args, '-a')}"


def security_interactive(args: list[str]) -> None:
    commands = sys.stdin.read()
    log("security", args, commands)
    if load().get("security_i_broken"):
        return
    for line in commands.splitlines():
        words = shlex.split(line)
        if words[0] == "add-generic-password":
            data = read_keychain(words[-1])
            obj(data["items"])[item_key(words)] = flag(words, "-w")
            keychain_file(words[-1]).write_text(json.dumps(data))


def security_item(verb: str, rest: list[str], data: dict[str, object]) -> None:
    items = obj(data["items"])
    key = item_key(rest)
    if key not in items:
        fail("security: The specified item could not be found in the keychain.", 44)
    if verb == "delete-generic-password":
        del items[key]
    elif "-w" in rest:
        sys.stdout.write(f"{items[key]}\n")


def security(args: list[str]) -> None:
    verb, rest = args[0], args[1:]
    if verb == "-i":
        security_interactive(args)
        return
    log("security", args)
    name = rest[-1]
    if verb == "create-keychain":
        path = keychain_file(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        empty: dict[str, object] = {}
        data: dict[str, object] = {
            "password": flag(rest, "-p"),
            "locked": True,
            "items": empty,
        }
        path.write_text(json.dumps(data))
        return
    data = read_keychain(name)
    if verb == "unlock-keychain":
        data["locked"] = flag(rest, "-p") != data["password"]
    elif verb == "set-keychain-settings":
        data["settings"] = rest[:-1]
    elif data["locked"]:
        fail("security: User interaction is not allowed.", 36)
    else:
        security_item(verb, rest, data)
    keychain_file(name).write_text(json.dumps(data))


# op: a 1Password account with Connect servers, vaults and tokens.


def op_publish(tokens: list[dict[str, object]]) -> None:
    """Tell the fake Connect API which live tokens reach which vaults."""
    live = {str(t["token"]): t["vaults"] for t in tokens if t["state"] == "ACTIVE"}
    (stub_dir() / "connect-tokens.json").write_text(json.dumps(live))


def op_token_create(account: dict[str, object], args: list[str]) -> None:
    vaults = flags(args, "--vault")
    granted = cast("list[str]", account["grants"])
    for vault in vaults:
        if vault not in granted:
            fail(f"[ERROR] the server has no access to the vault {vault}")
    tokens = rows(account["tokens"])
    count = len(tokens) + 1
    value = f"fake-connect-token-{count}"
    tokens.append(
        {
            "id": f"tok-{count}",
            "name": args[3],
            "state": "ACTIVE",
            "integrationId": flag(args, "--server"),
            "token": value,
            "vaults": vaults,
            "expires_in": flag(args, "--expires-in"),
        }
    )
    account["tokens"] = tokens
    sys.stdout.write(f"{load().get('op_token_output', value)}\n")


def op_list(account: dict[str, object], command: str, args: list[str]) -> None:
    key = command.split()[-2] + "s"
    entries = rows(account[key])
    if key == "tokens":
        entries = [e for e in entries if e["integrationId"] == flag(args, "--server")]
        keep = ("id", "name", "state", "integrationId")
    else:
        keep = ("id", "name")
    sys.stdout.write(json.dumps([{k: e[k] for k in keep} for e in entries]) + "\n")


def op_change(account: dict[str, object], command: str, args: list[str]) -> None:
    if command == "connect server create":
        Path("1password-credentials.json").write_text('{"stub": "credentials"}')
        rows(account["servers"]).append({"id": "srv-1", "name": args[3]})
    elif command == "vault create":
        vaults = rows(account["vaults"])
        vaults.append({"id": f"vlt-{len(vaults) + 1}", "name": args[2]})
    elif command == "connect vault grant":
        cast("list[str]", account["grants"]).append(flag(args, "--vault"))
    elif command == "connect vault revoke":
        cast("list[str]", account["grants"]).remove(flag(args, "--vault"))
    elif command == "connect token create":
        op_token_create(account, args)
    elif command == "connect token delete":
        for entry in rows(account["tokens"]):
            if entry["id"] == args[3]:
                entry["state"] = "REVOKED"
    else:
        fail(f"op stub: unknown command {command!r}")


LISTS = frozenset(
    {"connect server list", "connect token list", "vault list", "item list"}
)
# The item commands that take a JSON item on stdin.
ITEM_INPUT = frozenset({"item create", "item edit"})


def op_item(
    account: dict[str, object], command: str, args: list[str], stdin: str
) -> None:
    """Items by vault name. The create and edit stdin is the whole item."""
    vaults = obj(account.setdefault("items", {}))
    items = rows(vaults.setdefault(flag(args, "--vault"), []))
    if command == "item list":
        out = [{"id": i["id"], "title": i["title"]} for i in items]
        sys.stdout.write(json.dumps(out) + "\n")
        return
    if command == "item create":
        if args[2] != "-":
            fail(f"op stub: create without the item on stdin: {args}")
        items.append({**obj(json.loads(stdin)), "id": f"itm-{len(items) + 1}"})
        return
    matches = [i for i in items if args[2] in (i["id"], i["title"])]
    if len(matches) != 1:
        fail(f"[ERROR] {len(matches)} items match {args[2]}")
    if command == "item edit":
        items[items.index(matches[0])] = {
            **obj(json.loads(stdin)),
            "id": matches[0]["id"],
        }
    elif "--reveal" not in args:
        fail("op stub: item get conceals the fields without --reveal")
    else:
        sys.stdout.write(json.dumps(matches[0]) + "\n")


ON_A_SERVER = frozenset(
    {
        "connect vault grant",
        "connect vault revoke",
        "connect token list",
        "connect token create",
        "connect token delete",
    }
)


def op(args: list[str]) -> None:
    command = " ".join(args[:3] if args[0] == "connect" else args[:2])
    stdin = sys.stdin.read() if command in ITEM_INPUT else None
    log("op", args, stdin)
    if flag(args, "--account") != ACCOUNT:
        fail("[ERROR] no account given; the default account is the wrong one", 9)
    if command.endswith(" list") and (
        command not in LISTS or args[-4:-2] != ["--format", "json"]
    ):
        fail(f"op stub: unexpected list {args}")
    state = load()
    failures = obj(state.get("op_fail", {}))
    if command in failures:
        fail(f"[ERROR] {failures[command]}")
    raw = obj(state.get("op_raw", {}))
    if command in raw:
        sys.stdout.write(f"{raw[command]}\n")
        return
    empty: dict[str, object] = {"servers": [], "vaults": [], "grants": [], "tokens": []}
    account = obj(state.setdefault("op", empty))
    servers = [s["id"] for s in rows(account["servers"])]
    if command in ON_A_SERVER and flag(args, "--server") not in servers:
        fail(f"[ERROR] {command} needs --server and a server id: {args}")
    if args[0] == "item":
        op_item(account, command, args, stdin or "")
    elif command.endswith(" list"):
        op_list(account, command, args)
        return
    else:
        op_change(account, command, args)
    save(state)
    op_publish(rows(account["tokens"]))


TOOLS = {
    "chmod": chmod,
    "dscl": dscl,
    "getent": getent,
    "getfacl": getfacl,
    "gh": gh,
    "git": git,
    "groupadd": functools.partial(shadow, "groupadd"),
    "id": id_,
    "install": install,
    "ls": ls,
    "mise": mise,
    "op": op,
    "security": security,
    "setfacl": setfacl,
    "ssh": ssh,
    "sudo": sudo,
    "swift": swift,
    "tailscale": tailscale,
    "useradd": functools.partial(shadow, "useradd"),
    "usermod": functools.partial(shadow, "usermod"),
}


def main(tool: str, argv: list[str]) -> None:
    if tool not in READS_STDIN and tool != "op":
        log(tool, argv)
    TOOLS[tool](argv)
