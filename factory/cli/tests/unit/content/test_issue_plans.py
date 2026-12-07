from tbhbdev.content import issue_plans


def test_members_orders_by_rank_and_keeps_memberships() -> None:
    issues: list[dict[str, object]] = [
        {"id": "1", "plan_positions": {"a": 2, "b": 1}},
        {"id": "2", "plan_positions": {"a": 1}},
        {"id": "3", "plan_positions": {"b": 5}},
        {"id": "4"},
    ]

    listed = issue_plans.members(issues, "a")

    assert [(i["id"], i["rank"]) for i in listed] == [("2", 1), ("1", 2)]
    assert listed[1]["plan_positions"] == {"a": 2, "b": 1}
    assert "rank" not in issues[0]
