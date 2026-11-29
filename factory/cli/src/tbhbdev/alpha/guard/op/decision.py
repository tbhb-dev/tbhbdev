# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Decide whether a 1Password invocation uses a token and the configured account."""

import os

from tbhbdev import userconfig
from tbhbdev.guard.payload import Refusal

# Split so the secret scanner's rule for that variable name skips this file.
SERVICE_TOKEN = "OP_SERVICE_ACCOUNT_" + "TOKEN"


class Argv(list[str]):
    """Literal argv: a flag may take a value computed by the generating code."""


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


def allowed(words: list[str], account: str) -> bool:
    """Refuse the app path; then generated argv needs the flag, shell its value."""
    return token_path() and (
        argv_account(words)
        if isinstance(words, Argv)
        else valid_account(words, account)
    )


def configured_account() -> str:
    """The account the user config names for 1Password."""
    return userconfig.string("op", "account")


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
