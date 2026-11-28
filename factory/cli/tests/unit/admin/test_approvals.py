"""The operator's approval covers only changes named in the decision record."""

import pytest

from tbhbdev.admin.approvals import Approval, approved_decisions, rule_decisions
from tbhbdev.admin.request import load_approvals

REPOSITORY = "tbhb-dev/tbhbdev"
RULESET_ID = 28092610
PATH = f"/repos/{REPOSITORY}/rulesets/{RULESET_ID}"
THREADS = "required_review_thread_resolution"
DECISION = "2026-11-27-merge-does-not-require-resolved-threads"
APPROVAL = Approval(
    REPOSITORY, RULESET_ID, "pull_request", THREADS, value=False, decision=DECISION
)


def ruleset(value: object, **parameters: object) -> dict[str, object]:
    options = {THREADS: value, "require_last_push_approval": True, **parameters}
    return {
        "name": "main",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["~DEFAULT_BRANCH"], "exclude": []}},
        "rules": [
            {"type": "deletion"},
            {"type": "pull_request", "parameters": options},
        ],
    }


CURRENT = {
    **ruleset(value=True),
    "id": RULESET_ID,
    "source": REPOSITORY,
    "source_type": "Repository",
    "current_user_can_bypass": "never",
}


def test_approved_change() -> None:
    assert approved_decisions(PATH, CURRENT, ruleset(value=False), [APPROVAL]) == (
        DECISION,
    )


@pytest.mark.parametrize(
    "wanted",
    [
        {"type": "required_status_checks", "parameters": {THREADS: False}},
        {"type": "pull_request", "parameters": {}},
    ],
    ids=["changed-rule-type", "removed-parameter"],
)
def test_rule_change_exceeds_approval(wanted: object) -> None:
    current = {"type": "pull_request", "parameters": {THREADS: True}}
    assert rule_decisions(current, wanted, [APPROVAL]) is None


@pytest.mark.parametrize(
    ("path", "source", "ruleset_id"),
    [
        (PATH.replace(str(RULESET_ID), "7"), REPOSITORY, 7),
        (PATH.replace(REPOSITORY, "tbhb-dev/other"), "tbhb-dev/other", RULESET_ID),
        (PATH, REPOSITORY, 7),
        (PATH, "tbhb-dev/other", RULESET_ID),
    ],
)
def test_scope(path: str, source: str, ruleset_id: int) -> None:
    current = {**CURRENT, "id": ruleset_id, "source": source}
    assert approved_decisions(path, current, ruleset(value=False), [APPROVAL]) == ()


@pytest.mark.parametrize("value", [True, 0, "false", None])
def test_other_values(value: object) -> None:
    assert approved_decisions(PATH, CURRENT, ruleset(value), [APPROVAL]) == ()


@pytest.mark.parametrize(
    "body",
    [
        ruleset(value=False, require_last_push_approval=False),
        {
            **ruleset(value=False),
            "rules": [
                {"type": "pull_request", "parameters": {THREADS: False}},
            ],
        },
        {
            **ruleset(value=False),
            "bypass_actors": [{"actor_id": 5, "actor_type": "Team"}],
        },
        {
            **ruleset(value=False),
            "conditions": {"ref_name": {"include": ["refs/heads/dev"]}},
        },
        {**ruleset(value=False), "enforcement": "disabled"},
        {**ruleset(value=False), "name": "renamed"},
        {**ruleset(value=False), "target": "tag"},
        {k: v for k, v in ruleset(value=False).items() if k != "bypass_actors"},
    ],
)
def test_extra_changes(body: dict[str, object]) -> None:
    assert approved_decisions(PATH, CURRENT, body, [APPROVAL]) == ()


def test_empty_list_refuses_the_change() -> None:
    assert approved_decisions(PATH, CURRENT, ruleset(value=False), []) == ()


@pytest.mark.parametrize("missing", ["bypass_actors", "source_type"])
def test_incomplete_read(missing: str) -> None:
    current = {key: value for key, value in CURRENT.items() if key != missing}
    assert approved_decisions(PATH, current, ruleset(value=False), [APPROVAL]) == ()


COMPANION = "tbhb-dev/tbhbdev-private"
COMPANION_ID = 28093311
COMPANION_PATH = f"/repos/{COMPANION}/rulesets/{COMPANION_ID}"
STRICT = "strict_required_status_checks_policy"
COMPANION_DECISION = "2026-11-28-open-319"


def companion(threads: bool, strict: bool, **extra: object) -> dict[str, object]:
    return {
        **ruleset(value=threads),
        "rules": [
            {"type": "pull_request", "parameters": {THREADS: threads, **extra}},
            {"type": "required_status_checks", "parameters": {STRICT: strict}},
        ],
    }


COMPANION_CURRENT = {
    **companion(threads=True, strict=True),
    "id": COMPANION_ID,
    "source": COMPANION,
    "source_type": "Repository",
    "current_user_can_bypass": "never",
}


def test_packaged_list_names_the_companion_changes() -> None:
    assert [
        Approval(
            COMPANION,
            COMPANION_ID,
            rule,
            parameter,
            value=False,
            decision=COMPANION_DECISION,
        )
        for rule, parameter in [
            ("pull_request", THREADS),
            ("required_status_checks", STRICT),
        ]
    ] == [a for a in load_approvals() if a.repository == COMPANION]


@pytest.mark.parametrize(
    "wanted",
    [(False, True), (True, False), (False, False)],
    ids=["threads", "strict", "both"],
)
def test_companion_change_is_approved(wanted: tuple[bool, bool]) -> None:
    body = companion(*wanted)
    assert approved_decisions(
        COMPANION_PATH, COMPANION_CURRENT, body, load_approvals()
    ) == (COMPANION_DECISION,)


@pytest.mark.parametrize("wanted", [(False, True), (True, False), (False, False)])
def test_companion_change_is_not_approved_on_the_monorepo(
    wanted: tuple[bool, bool],
) -> None:
    current = {**COMPANION_CURRENT, "id": RULESET_ID, "source": REPOSITORY}
    assert COMPANION_DECISION not in approved_decisions(
        PATH, current, companion(*wanted), load_approvals()
    )


def test_companion_change_with_another_parameter_is_refused() -> None:
    body = companion(threads=False, strict=False, require_last_push_approval=False)
    assert (
        approved_decisions(COMPANION_PATH, COMPANION_CURRENT, body, load_approvals())
        == ()
    )
