# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Authorize, log and execute 1Password member administration."""

import json
import os
import stat
import subprocess  # nosec B404
import sys
import tempfile
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from tbhbdev import userconfig

VAULT_PREFIXES = ("host-", "ops-", "github-", "afakt-")
ACTIONS: dict[tuple[str, ...], set[str]] = {
    ("connect", "token"): {"delete", "list", "edit"},
    ("connect", "vault"): {"grant", "revoke"},
    ("connect", "server"): {"list", "get"},
    ("vault", "user"): {"grant", "revoke", "list"},
    ("vault", "group"): {"grant", "revoke", "list"},
    ("vault",): {"create", "get", "list"},
    ("item",): {"create", "edit", "get", "list"},
}
VALUE_FLAGS = (
    {"--allow-admins-to-manage", "--account", "--vault", "--server", "--name"}
    | {"--expires-in", "--user", "--group", "--permission", "--permissions"}
    | {"--description", "--icon", "--format", "--category", "--categories"}
    | {"--tags", "--title", "--url", "--ssh-generate-key"}
)
SWITCHES = {"--no-input", "--force", "-f", "--dry-run", "--favorite", "--long"} | {
    "--include-archive",
    "--generate-password",
}


@dataclass
class AdminCall:
    operands: list[str] = field(default_factory=list)
    options: dict[str, list[str]] = field(default_factory=dict)
    redacted: list[str] = field(default_factory=lambda: ["op"])

    def parse(self, words: list[str]) -> bool:
        """Consume only known flags so their values cannot stand in for verbs."""
        rest = iter(words)
        for word in rest:
            flag, equals, value = word.partition("=")
            if not word.startswith("-"):
                self.operands.append(word)
                self.redacted.append("<redacted>")
                continue
            if flag not in VALUE_FLAGS | SWITCHES:
                return False
            self.redacted.append(flag + ("=<redacted>" if equals else ""))
            if flag in VALUE_FLAGS:
                if not equals:
                    value = next(rest, "")
                    self.redacted.append("<redacted>")
                if not value or value.startswith("-"):
                    return False
                self.options.setdefault(flag, []).append(value)
        values = self.options.get("--allow-admins-to-manage", [])
        return set(values) <= {"true", "false"}

    def permitted(self, args: list[str]) -> bool:
        """Match command words before parsing any flags or operands."""
        size = 2 if tuple(args[:2]) in ACTIONS else 1
        group = tuple(args[:size])
        if len(args) <= size or args[size] not in ACTIONS.get(group, set()):
            return False
        self.redacted.extend(args[: size + 1])
        return self.parse(args[size + 1 :]) and self.scoped(group, args[size])

    def scoped(self, group: tuple[str, ...], action: str) -> bool:
        args = self.operands
        vaults = self.options.get("--vault", [])
        if not all(valid_vault(vault) for vault in vaults):
            return False
        if group == ("item",):
            human = self.options.get("--format") == ["human-readable"]
            return bool(vaults) and human and valid_item_operands(action, args)
        if group == ("vault",) and action == "list":
            return not args
        if group[0] == "vault" and (action == "list" or len(group) == 1):
            return len(args) == 1 and valid_vault(args[0])
        if group[0] == "vault" or group == ("connect", "vault"):
            return bool(vaults) and not args
        return len(args) == (0 if action == "list" else 1)


def valid_item_operands(action: str, args: list[str]) -> bool:
    required = 1 if action in {"get", "edit"} else 0
    if action in {"create", "edit"}:
        return len(args) >= required and all(map(valid_assignment, args[required:]))
    return len(args) == required


def valid_assignment(word: str) -> bool:
    # Reject escapes in the field so op cannot treat the first '=' as part
    # of a name and read a file as opadmin. Leave the value opaque.
    field_spec, equals, _ = word.partition("=")
    name, bracket, kind = field_spec.partition("[")
    return (
        bool(equals and name)
        and name.isascii()
        and "\\" not in name
        and "]" not in name
        and (not bracket or kind in {"text]", "concealed]", "url]"})
    )


def valid_vault(value: str) -> bool:
    return "," not in value and value.startswith(VAULT_PREFIXES)


def audit(argv: list[str]) -> bool:
    """Fail closed when the wrapper cannot record the authorization."""
    try:
        path = Path.home() / ".local/state/tbhb/guard/op-admin.jsonl"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = {
            "event": "authorized",
            "time": datetime.now(UTC).isoformat(),
            "argv": argv,
            "cwd": str(Path.cwd()),
        }
        fd = os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "a", encoding="utf-8") as stream:
            stream.write(json.dumps(entry) + "\n")
    except OSError:
        return False
    return True


LAPSE = "session lapsed: run /Users/opadmin/.local/bin/op-admin-signin once"
BIN = "/usr/bin:/bin"
OP = "/Users/opadmin/.local/bin/op"


def private(path: Path, mode: int) -> bool:
    info = path.lstat()
    return info.st_uid == os.getuid() and info.st_mode == mode


def environment(root: Path) -> dict[str, str]:
    return {
        "HOME": str(Path.home()),
        "PATH": BIN,
        "OP_CONFIG_DIR": str(root),
        "OP_BIOMETRIC_UNLOCK_ENABLED": "false",
        "OP_CACHE": "false",
    }


def member(env: dict[str, str], account: str, email: str, token: str) -> bool:
    if not token or not email or not account:
        return False
    env["OP_SESSION_agentadmin"] = token
    result = subprocess.run(  # nosec B603
        [OP, "whoami", "--account", account, "--format=json"],
        env=env,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        check=False,
    )
    if result.returncode:
        return False
    identity = json.loads(result.stdout)
    return isinstance(identity, dict) and identity.get("email") == email


def signin() -> int:
    """Let op prompt the operator directly. Only capture the raw session."""
    if len(sys.argv) != 1 or not sys.stdin.isatty() or not sys.stderr.isatty():
        return 1
    account = userconfig.string("op", "account")
    email = userconfig.string("op", "admin_email")
    root = Path.home() / ".config/op-admin"
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not private(root, stat.S_IFDIR | 0o700):
        return 1
    env = environment(root)
    if (root / "config").exists():
        args = ["signin", "--account", account]
    else:
        args = [
            "account",
            "add",
            "--address",
            account,
            "--email",
            email,
            "--shorthand",
            "agentadmin",
            "--signin",
        ]
    result = subprocess.run(  # nosec B603
        [OP, *args, "--raw"],
        env=env,
        stdout=subprocess.PIPE,
        check=False,
    )
    token = result.stdout.decode().strip()
    if result.returncode or not member(env, account, email, token):
        print("Could not verify agent-admin.", file=sys.stderr)
        return 1
    with tempfile.NamedTemporaryFile(dir=root, delete=False) as stream:
        stream.write(token.encode())
    Path(stream.name).replace(root / "session")
    return 0


def execute(args: list[str], account: str) -> int:
    root = Path.home() / ".config/op-admin"
    session = root / "session"
    env = environment(root)
    email = userconfig.optional_string("op", "admin_email")
    try:
        if (
            private(root, stat.S_IFDIR | 0o700)
            and private(session, stat.S_IFREG | 0o600)
            and member(env, account, email or "", session.read_text().strip())
        ):
            if args == ["whoami"]:
                return 0
            return subprocess.run(  # nosec B603
                [OP, *args],
                env=env,
                stdin=subprocess.DEVNULL,
                check=False,
            ).returncode
    except OSError, ValueError:
        pass
    print(LAPSE, file=sys.stderr)
    return 3


def main() -> int:
    """Both bundled and installed clients cross the same account boundary."""
    # Keep values out of the sudo command log. Unix arguments cannot contain NUL.
    command = "/Users/opadmin/.local/bin/tbhb-op-admin"
    return subprocess.run(  # nosec B603
        ["/usr/bin/sudo", "-n", "-H", "-u", "opadmin", "--", command],
        input=os.fsencode("\0".join(sys.argv[1:])),
        check=False,
    ).returncode


def authorize() -> int:
    """Run only the argv we validated, after recording the authorization."""
    args = os.fsdecode(sys.stdin.buffer.read()).split("\0")
    account = userconfig.string("op", "account")
    if args == ["whoami"]:
        return execute(args, account)
    call = AdminCall()
    permitted = call.permitted(args) and call.options.get("--account") == [account]
    if not account or not permitted or not audit(call.redacted):
        print("1Password admin policy or audit check failed.", file=sys.stderr)
        return 1
    return execute(args, account)
