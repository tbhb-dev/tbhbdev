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
ACTIONS = {
    ("connect", "token"): {"delete", "list", "edit"},
    ("connect", "vault"): {"grant", "revoke"},
    ("connect", "server"): {"list", "get"},
    ("vault", "user"): {"grant", "revoke", "list"},
    ("vault", "group"): {"grant", "revoke", "list"},
    ("vault",): {"create", "get", "list"},
    ("item",): {"create", "edit", "get", "list"},
}
VALUE_FLAGS = (
    {"--allow-admins-to-manage"}
    | {"--account", "--vault", "--server", "--name", "--expires-in"}
    | {"--user", "--group", "--permission", "--permissions"}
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
                if flag == "--allow-admins-to-manage" and value not in {
                    "true",
                    "false",
                }:
                    return False
                self.options.setdefault(flag, []).append(value)
        return True

    def permitted(self, args: list[str]) -> bool:
        """Match command words before parsing any flags or operands."""
        for group, actions in ACTIONS.items():
            size = len(group)
            if (
                tuple(args[:size]) == group
                and len(args) > size
                and args[size] in actions
            ):
                self.redacted.extend(args[: size + 1])
                return self.parse(args[size + 1 :]) and self.scoped(group, args[size])
        return False

    def scoped(self, group: tuple[str, ...], action: str) -> bool:
        operands = self.operands
        vaults = self.options.get("--vault", [])
        if not all(valid_vault(vault) for vault in vaults):
            return False
        if group == ("item",):
            return (
                bool(vaults)
                and self.options.get("--format") == ["human-readable"]
                and valid_item_operands(action, operands)
            )
        if group == ("vault",) and action == "list":
            return not operands
        if group[0] == "vault" and (len(group) == 1 or action == "list"):
            return len(operands) == 1 and valid_vault(operands[0])
        if group[0] == "vault" or group == ("connect", "vault"):
            return bool(vaults) and not operands
        return len(operands) == (0 if action == "list" else 1)


def valid_item_operands(action: str, operands: list[str]) -> bool:
    if action in {"get", "edit"}:
        if not operands:
            return False
        operands = operands[1:]
    if action in {"create", "edit"}:
        return all("=" in word for word in operands)
    return not operands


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
        with os.fdopen(
            os.open(path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600),
            "a",
            encoding="utf-8",
        ) as stream:
            stream.write(json.dumps(entry) + "\n")
    except OSError:
        return False
    return True


def main() -> int:
    """Run only the argv we validated, after recording the authorization."""
    args = sys.argv[1:]
    account = userconfig.string("op", "account")
    call = AdminCall()
    if not (
        account
        and call.permitted(args)
        and call.options.get("--account") == [account]
        and audit(call.redacted)
    ):
        print("1Password admin policy or audit check failed.", file=sys.stderr)
        return 1
    # The executable is fixed and the wrapper checked every argument above.
    return subprocess.run(["op", *args], check=False).returncode  # nosec B603 B607
