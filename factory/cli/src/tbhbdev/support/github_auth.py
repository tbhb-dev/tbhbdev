"""The one place that checks a GitHub token and sends it with an API request."""

import re

TOKEN_PATTERN = re.compile(r"[A-Za-z0-9_.~+/=-]+")


def is_token(value: object) -> bool:
    """Whether VALUE is a string of characters a GitHub token may hold."""
    return isinstance(value, str) and TOKEN_PATTERN.fullmatch(value) is not None


def bearer_headers(token: str) -> dict[str, str]:
    """The headers that send TOKEN with a GitHub API request."""
    return {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "Authorization": f"Bearer {token}",
    }
