import json
from datetime import date

from tbhbdev.adr_decision import DecisionContext, evaluate_decision


def _decision_row(
    number: int,
    title: str,
    decided: str,
    **overrides: object,
) -> dict[str, object]:
    record: dict[str, object] = {
        "id": f"decision:{number}",
        "type": "Decision",
        "status": overrides.get("status", "decided"),
        "decider": overrides.get("decider", "operator"),
        "decided_by": overrides.get("decider", "operator"),
        "dates": {"decided": decided, "created": decided},
        "basis": overrides.get("basis", ["operator-chat-2026-11-01"]),
        "scope": overrides.get("scope", []),
        "links": overrides.get("links", {}),
        "undo": "Revert the change.",
    }
    encoded = json.dumps({"version": 1, "values": record})
    body = overrides.get("body", "Decision body.")
    return {
        "id": f"00000000-0000-4000-8000-{number:012d}",
        "address": f"tbhb-dev/tbhbdev#{number}",
        "repo": "tbhb-dev/tbhbdev",
        "number": number,
        "title": title,
        "state": overrides.get("state", "closed"),
        "type": "Decision",
        "body": f"{body}\n\n```json tbhbdev-record\n{encoded}\n```\n",
        "fields": record,
        "comments": overrides.get("comments", []),
        "revisions": {"updated_at": f"{decided}T00:00:00Z"},
    }


def test_v2_operator_bases_and_relay_search_lead() -> None:
    valid_op = _decision_row(
        10,
        "Operator chat ruling",
        "2026-12-01",
        basis=["operator-chat-2026-12-01"],
    )
    relay_only = _decision_row(
        11,
        "Relayed operator ruling",
        "2026-12-01",
        basis=["relay:agent-session-42", "report:2026-12-01-notes"],
    )
    non_op_basis = _decision_row(
        12,
        "PR-only operator claim",
        "2026-12-01",
        basis=["pr:42"],
    )

    ctx = DecisionContext(as_of=date(2026, 12, 2))
    ev_op = evaluate_decision(valid_op, context=ctx)
    assert ev_op["authority"] == "operator"
    assert ev_op["operator_bases"] == ["operator-chat-2026-12-01"]
    assert ev_op["search_leads"] == []

    ev_relay = evaluate_decision(relay_only, context=ctx)
    assert ev_relay["actual_duty"] == "operator"
    assert ev_relay["authority"] == "unknown"
    assert ev_relay["operator_bases"] == []
    assert ev_relay["search_leads"] == ["relay:agent-session-42"]

    ev_pr = evaluate_decision(non_op_basis, context=ctx)
    assert ev_pr["authority"] == "unknown"
    assert ev_pr["operator_bases"] == []


def test_ac3_incomplete_makes_authority_unknown() -> None:
    row = _decision_row(1, "Cache policy", "2026-12-01")
    incomplete = evaluate_decision(
        row,
        context=DecisionContext(
            as_of=date(2026, 12, 2), complete=False, problems=("truncated page",)
        ),
    )
    assert incomplete["authority"] == "unknown"
