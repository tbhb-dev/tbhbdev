# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Authorize, log and execute 1Password app administration."""

import json
import os
import subprocess  # nosec B404
import sys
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
    | {"--tags", "--title", "--url", "--template", "--ssh-generate-key"}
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
        return len(args) >= required and all("=" in word for word in args[required:])
    return len(args) == required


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


def main() -> int:
    """Run only the argv we validated, after recording the authorization."""
    args = sys.argv[1:]
    account = userconfig.string("op", "account")
    call = AdminCall()
    permitted = call.permitted(args) and call.options.get("--account") == [account]
    if not account or not permitted or not audit(call.redacted):
        print("1Password admin policy or audit check failed.", file=sys.stderr)
        return 1
    # Forward the validated arguments without a shell.
    return subprocess.run(["op", *args], check=False).returncode  # nosec B603 B607
