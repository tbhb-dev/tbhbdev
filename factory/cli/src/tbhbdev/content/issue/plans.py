"""Select the issues in a plan from their per-plan positions."""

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
