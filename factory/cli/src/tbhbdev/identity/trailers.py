# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Merge attribution trailers and validate their timestamps."""

import re
from datetime import UTC, datetime
from typing import TYPE_CHECKING
lazy from pathlib import Path

from tbhbdev.repo.location import git

if TYPE_CHECKING:
    from collections.abc import Mapping, Sequence

KEY_GEN = "Generated-by"
KEY_ASSIST = "Assisted-by"
# The part a session played in the PR; attribute values hold no spaces.
PARTS = ("build", "stack-parent", "review-fix", "refinement")
START_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
START_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", re.ASCII)
START_ATTR = re.compile(r"(?<![^\s;])started_at=([^\s;]+)")


def utc(timestamp: float) -> str:
    """A UTC ISO 8601 time with whole seconds and a Z suffix."""
    return datetime.fromtimestamp(timestamp, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def branch_created_at(top: Path) -> str | None:
    """Return the first branch creation time in the current branch's reflog."""
    code, branch = git("symbolic-ref", "--quiet", "HEAD", cwd=top)
    if code != 0:
        return None
    _, log = git(
        "reflog",
        "show",
        "--grep-reflog=^branch: Created from ",
        "--date=raw",
        "--format=%gd",
        branch,
        cwd=top,
    )
    matches = re.findall(r"@\{(\d+) [+-]\d{4}\}", log)
    return utc(int(matches[-1])) if matches else None


def start_ok(value: object) -> str | None:
    """A ``started_at`` value (case preserved) if it is a real UTC time."""
    if not isinstance(value, str) or not START_RE.fullmatch(value):
        return None
    try:
        datetime.strptime(value, START_FORMAT).replace(tzinfo=UTC)  # DTZ007
    except ValueError:
        return None
    return value


def trailer_start(value: str) -> str:
    """A trailer value's valid ``started_at``, or an empty string without one."""
    found = START_ATTR.search(value)
    return (found and start_ok(found[1])) or ""


def replace_trailer_fields(value: str, fields: Mapping[str, str | None]) -> str:
    """Update only the specified attributes in the trailer's attribute blob."""
    blob = next(token for token in value.split() if "=" in token)
    pairs = [pair for pair in blob.split(";") if pair.partition("=")[0] not in fields]
    pairs.extend(f"{key}={field}" for key, field in fields.items() if field)
    return value.replace(blob, ";".join(sorted(pairs)))


def identity_key(value: str) -> tuple[str, ...]:
    """Who a trailer value names.

    An LLM value names harness slug, model, session, subagent; a tool value
    names ``tbhbdev``, command, launch.
    """
    kind, blob = value.split()[:2]
    attrs = {
        key: val for key, _, val in (pair.partition("=") for pair in blob.split(";"))
    }
    if kind == "tbhbdev":
        return (kind, attrs["command"], attrs.get("launch", ""))
    return (
        attrs["harness"].partition(":")[0],
        attrs.get("model", ""),
        attrs.get("session", ""),
        attrs.get("subagent", ""),
    )


def merge_pr_trailers(
    found: Sequence[tuple[str, str]], posting: str | None
) -> list[tuple[str, str]]:
    """Deduplicate (key, value) trailers by identity; Generated-by wins.

    The posting agent's value is added as Assisted-by when its identity is
    absent. Generated-by lines come first, as the commit-msg check requires.
    Each identity keeps its oldest commit trailer timestamp.
    """
    roles: dict[tuple[str, ...], tuple[str, str]] = {}
    starts: dict[tuple[str, ...], str] = {}
    for key, value in found:
        ident = identity_key(value)
        if start := trailer_start(value):
            starts[ident] = min(start, starts.get(ident, start))
        if ident not in roles or (key == KEY_GEN and roles[ident][0] != key):
            roles[ident] = (key, value)
    if posting is not None and identity_key(posting) not in roles:
        roles[identity_key(posting)] = (KEY_ASSIST, posting)
    for ident, start in starts.items():
        key, value = roles[ident]
        if trailer_start(value) != start:
            value = replace_trailer_fields(value, {"started_at": start})
            roles[ident] = key, value
    return sorted(roles.values(), key=lambda pair: pair[0] != KEY_GEN)


ATTR_ORDER = [
    "class",
    "command",
    "effort",
    "harness",
    "launch",
    "model",
    "part",
    "recovered",
    "session",
    "started_at",
    "subagent",
    "surface",
    "variant",
    "version",
]


def format_value(attrs: Mapping[str, str]) -> str:
    """Render ``LLM k=v;...`` in the grammar's attribute order."""
    return "LLM " + ";".join(f"{k}={attrs[k]}" for k in ATTR_ORDER if attrs.get(k))


LLM_LINE = re.compile(
    r"^(Generated-by|Assisted-by):[ \t]*((?:LLM|tbhbdev)\b.*)$", re.MULTILINE
)


LLM_LINES = re.compile(
    r"^(?:Generated-by|Assisted-by):[ \t]*(?:LLM|tbhbdev)\b.*\n?", re.MULTILINE
)


AGENT_ATTR = re.compile(r"(?<![^\s;])(session|subagent)=([^\s;]+)")


ATTR_PAIR = re.compile(r"(?<![^\s;])([a-z_]+)=([^\s;]+)")


type Trailer = tuple[str, str]


def llm_trailers(text: str) -> list[Trailer]:
    """The (key, value) of each ``LLM`` trailer line in a message."""
    return [(m[1], m[2]) for m in LLM_LINE.finditer(text)]


def trailer_agent(value: str) -> tuple[str | None, str | None]:
    """(session, subagent) named by a trailer value; None where absent."""
    attrs = dict(AGENT_ATTR.findall(value))
    return attrs.get("session"), attrs.get("subagent")


def without_start(value: str) -> str:
    """A trailer value with its ``started_at`` attribute left out."""
    parts = value.split(";")
    return ";".join(p for p in parts if not p.startswith("started_at="))


def earliest_starts(found: list[Trailer]) -> list[Trailer]:
    """Each trailer replaced by its twin with the earliest start.

    Twins have the same key and the same value apart from ``started_at``, so
    the hook's re-stamp of an amended commit collapses onto the original line.
    A line that differs in any other attribute stays apart, which means a
    hand-written early time cannot replace the hook's line and drop its
    ``launch``. The twin with the earliest ``started_at`` replaces the rest, so
    a value with the field beats one without it.
    """
    best: dict[tuple[str, str], str] = {}
    for key, value in found:
        twin = (key, without_start(value))
        start = trailer_start(value)
        if start and (twin not in best or start < trailer_start(best[twin])):
            best[twin] = value
    return [(k, best.get((k, without_start(v)), v)) for k, v in found]


def merge_trailers(found: list[Trailer]) -> list[Trailer]:
    """Deduplicated, ``Generated-by`` first; Generated-by beats Assisted-by.

    An agent with any ``Generated-by`` loses its ``Assisted-by`` lines, and
    one agent's lines merge into the one with the earliest ``started_at``.
    """
    generated = {trailer_agent(v) for k, v in found if k == KEY_GEN}
    kept = [
        (k, v)
        for k, v in earliest_starts(found)
        if k == KEY_GEN or trailer_agent(v) not in generated
    ]
    return sorted(dict.fromkeys(kept), key=lambda kv: kv[0] != KEY_GEN)


def last_paragraph(text: str) -> str:
    """The final non-empty paragraph of ``text``, or an empty string."""
    paragraph: list[str] = []
    for line in reversed(text.splitlines()):
        if line.strip():
            paragraph.append(line)
        elif paragraph:
            break
    return "\n".join(reversed(paragraph))


def has_generated_trailer(text: str) -> bool:
    """Whether the final paragraph of ``text`` has a ``Generated-by`` LLM trailer."""
    return any(key == KEY_GEN for key, _ in llm_trailers(last_paragraph(text)))


def ensure_generated_trailer(text: str, trailer: str | None = None) -> str:
    """Return ``text`` with a ``Generated-by`` trailer in its final paragraph.

    If ``text`` already ends with a ``Generated-by`` trailer paragraph, it is
    returned unchanged. Otherwise, ``trailer`` (a full ``Generated-by: ...``
    line or trailer value) is appended as a new paragraph; when ``trailer`` is
    omitted or empty, ``ValueError`` is raised.
    """
    if has_generated_trailer(text):
        return text
    if not trailer or not trailer.strip():
        msg = "missing Generated-by trailer in final paragraph"
        raise ValueError(msg)
    line = trailer.strip()
    if not line.startswith(f"{KEY_GEN}:"):
        line = f"{KEY_GEN}: {line}"
    body = text.rstrip()
    return f"{body}\n\n{line}\n" if body else f"{line}\n"
