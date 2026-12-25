"""Detect tool events in Codex's JSON output."""

from typing import TYPE_CHECKING

from tbhbdev.agent.model import Harness
from tbhbdev.support.json import as_dict, from_json

if TYPE_CHECKING:
    from collections.abc import Iterable, Iterator

    from tbhbdev.agent.run_host.state import Run
    from tbhbdev.support.json import Json


def codex_events(lines: Iterable[str]) -> Iterator[Json]:
    """Yield the JSON objects in a Codex output stream."""
    for line in lines:
        try:
            event = as_dict(from_json(line))
        except ValueError, RecursionError:
            continue
        if event is not None:
            yield event


def used_tool(run: Run) -> bool:
    """Whether Codex started or completed an item that represents a tool."""
    if run.request.harness is not Harness.CODEX:
        return False
    with run.files.path("out").open(encoding="utf-8", errors="replace") as stream:
        for event in codex_events(stream):
            if (
                event.get("type") in ("item.started", "item.completed")
                and (item := as_dict(event.get("item"))) is not None
                and item.get("type") not in ("agent_message", "reasoning", "error")
            ):
                return True
    return False
