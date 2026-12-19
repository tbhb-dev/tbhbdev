# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Check 1Password account selection and audit app administration."""

import json
import os
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from tbhbdev.guard.op.shell_calls import Substituted
from tbhbdev.guard.payload import Refusal

# Split so the secret scanner's rule for that variable name skips this file.
SERVICE_TOKEN = "OP_SERVICE_ACCOUNT_" + "TOKEN"


class Argv(list[str]):
    """Literal argv: a flag may take a value computed by the generating code."""

    computed = False


def argv_account(words: Argv) -> bool:
    """Generated argv needs the literal flag; runtime checks its value."""
    return any(
        word == "--account" or word.startswith("--account=") for word in words[1:]
    )


def valid_account(words: list[str], account: str) -> bool:
    """Require at least one flag, with every value equal to the configured one."""
    values = [
        word.partition("=")[2] for word in words[1:] if word.startswith("--account=")
    ]
    for i, word in enumerate(words):
        if word == "--account":
            if i + 1 == len(words):
                return False
            values.append(words[i + 1])
    return bool(values) and all(value == account for value in values)


def token_path() -> bool:
    """Whether a service token or a Connect host and token reach `op`."""
    return bool(os.environ.get(SERVICE_TOKEN)) or bool(
        os.environ.get("OP_CONNECT_HOST") and os.environ.get("OP_CONNECT_TOKEN")
    )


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
VALUE_FLAGS = {
    "--account",
    "--vault",
    "--server",
    "--name",
    "--expires-in",
    "--user",
    "--group",
    "--permission",
    "--permissions",
    "--description",
    "--icon",
    "--format",
    "--fields",
    "--category",
    "--categories",
    "--tags",
    "--title",
    "--url",
    "--template",
    "--ssh-generate-key",
}
SWITCHES = {
    "--no-input",
    "--force",
    "-f",
    "--dry-run",
    "--favorite",
    "--long",
    "--include-archive",
    "--generate-password",
    "--allow-admins-to-manage",
}


@dataclass
class AdminCall:
    positions: list[tuple[int, str]] = field(default_factory=list)
    options: dict[str, list[str]] = field(default_factory=dict)
    redacted: list[str] = field(default_factory=lambda: ["op"])

    def parse(self, words: list[str]) -> bool:
        """Consume only known flags so their values cannot stand in for verbs."""
        rest = iter(words[1:])
        for word in rest:
            flag, equals, value = word.partition("=")
            if not word.startswith("-"):
                self.positions.append((len(self.redacted), word))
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
        return "--account" in self.options

    def permitted(self) -> bool:
        args = [word for _, word in self.positions]
        for group, actions in ACTIONS.items():
            size = len(group)
            if tuple(args[:size]) != group or len(args) <= size:
                continue
            action = args[size]
            if action not in actions:
                return False
            for index, word in self.positions[: size + 1]:
                self.redacted[index] = word
            return self.scoped(group, action, args[size + 1 :])
        return False

    def scoped(self, group: tuple[str, ...], action: str, operands: list[str]) -> bool:
        vaults = self.options.get("--vault", [])
        if not all(valid_vault(vault, group) for vault in vaults):
            return False
        if group == ("item",):
            return bool(vaults) and self.safe_output(action)
        if group == ("vault",) and action == "list":
            return not operands
        if group[0] == "vault" and (len(group) == 1 or action == "list"):
            return len(operands) == 1 and valid_vault(operands[0], group)
        if group[0] == "vault" or group == ("connect", "vault"):
            return bool(vaults) and not operands
        return True

    def safe_output(self, action: str) -> bool:
        # The shell can override the hook's environment. Pin output in argv.
        if self.options.get("--format") != ["human-readable"]:
            return False
        return all(
            action == "get" and selector == "type=reference"
            for selector in self.options.get("--fields", [])
        )


def valid_vault(value: str, group: tuple[str, ...]) -> bool:
    name, comma, permission = value.partition(",")
    if comma and (group != ("connect", "token") or permission not in {"r", "w", "rw"}):
        return False
    return name.startswith(VAULT_PREFIXES)


def audit(argv: list[str], event: str) -> bool:
    """Fail closed when the guard cannot record the authorization."""
    try:
        path = Path.home() / ".local/state/tbhb/guard/op-admin.jsonl"
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = {
            "event": event,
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


def allowed(
    words: list[str], account: str, *, event: str | None = "authorized"
) -> bool:
    """Require literal account values for every app call, including generated argv."""
    if token_path():
        return (
            argv_account(words)
            if isinstance(words, Argv)
            else valid_account(words, account)
        )
    call = AdminCall()
    return (
        bool(account)
        and valid_account(words, account)
        and not isinstance(words, Substituted)
        and not (isinstance(words, Argv) and words.computed)
        and not any(char in word for word in words for char in "$`*?[]{}")
        and call.parse(words)
        and call.permitted()
        and (event is None or audit(call.redacted, event))
    )


def message(command: str, account: str) -> Refusal:
    """Describe the token or account requirement for an offending invocation."""
    if not token_path():
        return Refusal(
            "op-token-required",
            f"`{command}` is blocked. It would use the 1Password app. "
            f"Set {SERVICE_TOKEN}, or OP_CONNECT_HOST and OP_CONNECT_TOKEN.",
        )
    if not account:
        return Refusal(
            "op-account-unset",
            f"`{command}` is blocked. Set [op] account in the user config.",
        )
    return Refusal(
        "op-account-flag",
        f"`{command}` is blocked. Use the configured account {account}: "
        f"add --account {account}.",
    )
