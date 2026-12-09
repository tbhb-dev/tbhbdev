"""The agent config table the config tests start from, and edits of it."""

import copy
from typing import cast

lazy from tbhbdev.support.json import Json

MISSING = object()
REFERENCE = "must be a vault/item/field reference"
PATHS = "must not contain a NUL or '..' part"
NON_BLANK = "must be a non-blank string"

GOOD: Json = {
    "launch_wait_seconds": 120,
    "agy_timeout": "900s",
    "kill_grace_seconds": 10,
    "max_run_minutes": 120,
    "sockets_dir": "/example/sockets",
    "sandbox": {
        "audit_dir": ".local/state/example-audit",
        "path": {
            "linux": [".local/bin", "/usr/local/bin", "/usr/bin"],
            "macos": [".local/bin", "/opt/homebrew/bin", "/usr/bin"],
        },
    },
    "codex": {"web_search": {"build": "cached", "review": "disabled"}},
    "credentials": {
        "agent": {
            "docker": "example-vault/example-docker/config",
            "reviews_app_client_id": "example-vault/example-app/client_id",
            "reviews_app_pem": "example-vault/example-app/private_key",
            "pull_requests_app_client_id": "example-vault/example-pr/client_id",
            "pull_requests_app_pem": "example-vault/example-pr/private_key",
            "signing": "example-vault/example-signing/private_key",
        }
    },
    "claude": {
        "default_profile": "primary",
        "profiles": {
            "primary": {"token": "example/primary/token"},  # nosec B105
            "secondary": {
                "token": "example/secondary/token",  # nosec B105
            },
        },
    },
    "host": [
        {
            "name": "example-linux",
            "os": "linux",
            "shell": "bash",
            "account": "agent",
            "accounts": ["agent"],
        }
    ],
}


def edited(*path: str | int, value: object = MISSING) -> Json:
    """GOOD with the value at PATH replaced, or removed when VALUE is MISSING."""
    table = copy.deepcopy(GOOD)
    node: object = table
    for step in path[:-1]:
        node = cast("dict[str | int, object]", node)[step]
    holder = cast("dict[str | int, object]", node)
    if value is MISSING:
        del holder[path[-1]]
    else:
        holder[path[-1]] = value
    return table


GH_REFERENCE = "example-vault/example-gh/token"
GOOD_ACCOUNT = cast("Json", cast("Json", GOOD["credentials"])["agent"])


def gh_only() -> Json:
    """GOOD with `gh` in place of the pull-requests App keys."""
    table = edited("credentials", "agent", "gh", value=GH_REFERENCE)
    account = cast("Json", cast("Json", table["credentials"])["agent"])
    del account["pull_requests_app_client_id"]
    del account["pull_requests_app_pem"]
    return table
