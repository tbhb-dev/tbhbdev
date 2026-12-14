"""Read ordered Plan membership and dependency layers."""

from graphlib import CycleError, TopologicalSorter

from tbhbdev.content.issue.relations import _string_list
from tbhbdev.content.model import Refused
lazy from tbhbdev.support.json import JSON


def members(issues: list[JSON], plan: str | None) -> list[JSON]:
    """Return the issues in a plan by rank, with all of their memberships kept.

    Without a plan, return the issues unchanged.

    Each issue keeps an independent position per plan in ``plan_positions``.
    """
    if plan is None:
        return issues
    ranked: list[tuple[int, JSON]] = [
        (positions[plan], item)
        for item in issues
        if isinstance(positions := item.get("plan_positions"), dict)
        and isinstance(positions.get(plan), int)
    ]
    ranked.sort(key=lambda pair: pair[0])
    return [item | {"rank": rank} for rank, item in ranked]


def dependency_layers(issues: list[JSON]) -> list[JSON]:
    """Annotate issues with zero-based layers among the selected issues."""
    by_id: dict[str, JSON] = {}
    for row in issues:
        issue_id = row.get("id")
        if not isinstance(issue_id, str) or not issue_id or issue_id in by_id:
            msg = "--layers requires unique, non-empty issue IDs"
            raise Refused(msg)
        by_id[issue_id] = row
    graph = TopologicalSorter(
        {
            issue_id: [
                blocker
                for blocker in _string_list(row, "blocked_by")
                if blocker in by_id
            ]
            for issue_id, row in by_id.items()
        }
    )
    try:
        graph.prepare()
    except CycleError as exc:
        msg = "cannot layer issues with a dependency cycle"
        raise Refused(msg) from exc
    layers: dict[str, int] = {}
    layer = 0
    while graph.is_active():
        ready = graph.get_ready()
        layers.update(dict.fromkeys(ready, layer))
        graph.done(*ready)
        layer += 1
    return [row | {"layer": layers[issue_id]} for issue_id, row in by_id.items()]
