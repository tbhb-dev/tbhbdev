"""Select the issues in a plan from their per-plan positions."""


def members(
    issues: list[dict[str, object]], plan: str | None
) -> list[dict[str, object]]:
    """Return the issues in a plan by rank, with all of their memberships kept.

    Without a plan, return the issues unchanged.

    Each issue keeps an independent position per plan in ``plan_positions``.
    """
    if plan is None:
        return issues
    ranked: list[tuple[int, dict[str, object]]] = [
        (positions[plan], item)
        for item in issues
        if isinstance(positions := item.get("plan_positions"), dict)
        and isinstance(positions.get(plan), int)
    ]
    ranked.sort(key=lambda pair: pair[0])
    return [item | {"rank": rank} for rank, item in ranked]
