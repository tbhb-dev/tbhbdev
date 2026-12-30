"""Pure policy for the body that creates an organization webhook."""

import json
import re
from urllib.parse import urlsplit

from tbhbdev.admin.policy.paths import ORG
lazy from tbhbdev.support.json import JSON

ORG_HOOKS = re.compile(rf"{ORG}/hooks")
EVENT = re.compile(r"[a-z0-9_]+")
# A match of the whole authority leaves no room for a user, password, or port.
HOST = re.compile(r"(?:[a-z0-9-]+\.)+tbhb\.dev", re.IGNORECASE | re.ASCII)
MIN_SECRET = 32


def accepted_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    # The rebuilt text differs when the URL has a query or fragment, even an
    # empty one, or a character that urlsplit drops.
    return (
        url == f"https://{parsed.netloc}{parsed.path}"
        and HOST.fullmatch(parsed.netloc) is not None
        and parsed.path != ""
    )


def accepted_events(events: object) -> bool:
    """Each event by name, so ``*`` never subscribes to events added later."""
    if not isinstance(events, list):
        return False
    names: list[object] = events
    return (
        bool(names)
        and all(isinstance(name, str) and EVENT.fullmatch(name) for name in names)
        and len(set(names)) == len(names)
    )


def accepted_config(value: object) -> bool:
    if not isinstance(value, dict):
        return False
    config: JSON = value
    if config.keys() != {"url", "content_type", "insecure_ssl", "secret"}:
        return False
    signing = config["secret"]
    return (
        accepted_url(config["url"])
        and config["content_type"] == "json"
        and config["insecure_ssl"] == "0"
        and isinstance(signing, str)
        and len(signing) >= MIN_SECRET
    )


def accepted(body: JSON) -> bool:
    """``active`` is required, because GitHub turns on a webhook without it."""
    return (
        body.keys() == {"name", "active", "events", "config"}
        and body["name"] == "web"
        and isinstance(body["active"], bool)
        and accepted_events(body["events"])
        and accepted_config(body["config"])
    )


def refusal(method: str, path: str, body: JSON | None) -> str:
    """Refuse a new organization webhook outside the accepted form."""
    if method == "POST" and ORG_HOOKS.fullmatch(path) and not accepted(body or {}):
        return "invalid_body"
    return ""


def secret(body: bytes) -> str:
    """The webhook secret that a request body carries, or an empty string."""
    try:
        return str(json.loads(body)["config"]["secret"])
    except ValueError, KeyError, TypeError:
        return ""


def without(text: str, signing: str) -> str:
    """``text`` without ``signing``, however a JSON answer escapes it."""
    if not signing:
        return text
    try:
        # Writing the answer again leaves one spelling for each string.
        plain = json.dumps(json.loads(text), ensure_ascii=False)
    except ValueError, RecursionError:
        plain = text
    spelled = json.dumps(signing, ensure_ascii=False)[1:-1]
    if spelled in plain:
        text = plain.replace(spelled, "[redacted]")
    return text.replace(signing, "[redacted]")
