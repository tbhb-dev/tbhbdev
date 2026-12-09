"""Administrative policy for creating repository rulesets."""

import itertools
import sys
from importlib import import_module
from unittest.mock import patch

import pytest

import tbhbdev
from tbhbdev.admin.policy import rules, ruleset

RULESET_PATH = "/repos/tbhb-dev/widget/rulesets"
RELEASE_RULESET_PATH = "/repos/tbhb-dev/tbhbdev/rulesets"
RELEASE_APP_ID = 12345
RELEASE_APP = {
    "actor_id": RELEASE_APP_ID,
    "actor_type": "Integration",
    "bypass_mode": "always",
}
RELEASE_TAGS = [
    "refs/tags/factory/config/v*",
    "refs/tags/factory/support/v*",
    "refs/tags/factory/x/v*",
]


@pytest.fixture
def release_ruleset() -> dict[str, object]:
    return {
        "name": "go-module-tag-creation",
        "target": "tag",
        "enforcement": "active",
        "conditions": {"ref_name": {"include": RELEASE_TAGS, "exclude": []}},
        "bypass_actors": [RELEASE_APP],
        "rules": [{"type": "creation"}],
    }


@pytest.mark.parametrize("include", list(itertools.permutations(RELEASE_TAGS)))
def test_module_tag_patterns_are_accepted_in_any_order(
    release_ruleset: dict[str, object], include: tuple[str, ...]
) -> None:
    exclude: list[str] = []
    body = {
        **release_ruleset,
        "conditions": {"ref_name": {"include": list(include), "exclude": exclude}},
    }
    verdict = rules.check(
        "POST", RELEASE_RULESET_PATH, body, release_app_id=RELEASE_APP_ID
    )
    assert verdict.allowed


def test_module_tag_updates_and_deletions_may_be_blocked_for_everyone(
    release_ruleset: dict[str, object],
) -> None:
    actors: list[object] = []
    body = {
        **release_ruleset,
        "rules": [{"type": "update"}, {"type": "deletion"}],
        "bypass_actors": actors,
    }
    assert rules.check("POST", RELEASE_RULESET_PATH, body).allowed


@pytest.mark.parametrize(
    "changes",
    [
        {"bypass_actors": []},
        {"bypass_actors": [12345]},
        {"bypass_actors": [{**RELEASE_APP, "actor_id": 12346}]},
        {"bypass_actors": [{**RELEASE_APP, "actor_id": 12345.0}]},
        {"bypass_actors": [{**RELEASE_APP, "actor_type": "Team"}]},
        {"bypass_actors": [{**RELEASE_APP, "bypass_mode": "pull_request"}]},
        {"bypass_actors": [RELEASE_APP, RELEASE_APP]},
        {"conditions": {"ref_name": {"include": ["refs/tags/*"], "exclude": []}}},
        {"conditions": {"ref_name": {"include": RELEASE_TAGS[:2], "exclude": []}}},
        {"conditions": {"ref_name": {"include": RELEASE_TAGS, "exclude": ["~ALL"]}}},
        {"rules": [{"type": "creation"}, {"type": "update"}]},
        {"rules": [{"type": "update"}, {"type": "deletion"}]},
        {"rules": [{"type": "update"}], "bypass_actors": []},
    ],
)
def test_other_module_tag_rulesets_are_refused(
    release_ruleset: dict[str, object], changes: dict[str, object]
) -> None:
    verdict = rules.check(
        "POST",
        RELEASE_RULESET_PATH,
        {**release_ruleset, **changes},
        release_app_id=RELEASE_APP_ID,
    )
    assert verdict.code == "protection_weakening"


def test_the_release_app_gets_no_bypass_on_other_repositories_or_branches(
    release_ruleset: dict[str, object],
) -> None:
    branch = {**live_ruleset(), "bypass_actors": [RELEASE_APP]}
    for path, body in [(RULESET_PATH, release_ruleset), (RELEASE_RULESET_PATH, branch)]:
        verdict = rules.check("POST", path, body, release_app_id=RELEASE_APP_ID)
        assert verdict.code == "protection_weakening"


def live_ruleset() -> dict[str, object]:
    """The shape of the live `main` ruleset on tbhb-dev/tbhbdev."""
    return {
        "name": "main",
        "target": "branch",
        "enforcement": "active",
        "conditions": {"ref_name": {"exclude": [], "include": ["~DEFAULT_BRANCH"]}},
        "bypass_actors": [],
        "rules": [
            {"type": "deletion"},
            {"type": "non_fast_forward"},
            {"type": "required_linear_history"},
            {"type": "required_signatures"},
            {
                "type": "pull_request",
                "parameters": {
                    "required_approving_review_count": 1,
                    "allowed_merge_methods": ["squash"],
                },
            },
            {
                "type": "required_status_checks",
                "parameters": {
                    "required_status_checks": [
                        {"context": "conclusion", "integration_id": 15368}
                    ]
                },
            },
        ],
    }


def with_rules(*rules: object) -> dict[str, object]:
    return {**live_ruleset(), "rules": list(rules)}


def pull_request(count: object) -> dict[str, object]:
    return {
        "type": "pull_request",
        "parameters": {"required_approving_review_count": count},
    }


def pull_request_with(**parameters: object) -> dict[str, object]:
    return {
        "type": "pull_request",
        "parameters": {"required_approving_review_count": 1, **parameters},
    }


def pull_request_methods(methods: object) -> dict[str, object]:
    return {
        "type": "pull_request",
        "parameters": {
            "required_approving_review_count": 1,
            "allowed_merge_methods": methods,
        },
    }


def status_checks(*entries: object) -> dict[str, object]:
    return {
        "type": "required_status_checks",
        "parameters": {"required_status_checks": list(entries)},
    }


def test_the_live_ruleset_shape_may_be_created() -> None:
    assert rules.check("POST", RULESET_PATH, live_ruleset()).allowed


def test_a_check_and_a_pull_request_rule_may_leave_the_optional_fields_out() -> None:
    body = with_rules(pull_request(1), status_checks({"context": "conclusion"}))
    assert rules.check("POST", RULESET_PATH, body).allowed


@pytest.mark.parametrize(
    "parameters",
    [
        {"require_code_owner_review": False},
        {"required_reviewers": []},
        {"dismiss_stale_reviews_on_push": True, "require_last_push_approval": True},
    ],
)
def test_a_pull_request_rule_may_carry_the_live_review_options(
    parameters: dict[str, object],
) -> None:
    body = with_rules(pull_request_with(**parameters))
    assert rules.check("POST", RULESET_PATH, body).allowed


def test_a_pull_request_rule_may_carry_every_live_review_option() -> None:
    rule = pull_request_with(
        dismiss_stale_reviews_on_push=True,
        required_reviewers=[],
        require_code_owner_review=False,
        dismissal_restriction={"enabled": False, "allowed_actors": []},
        require_last_push_approval=True,
        required_review_thread_resolution=True,
        require_extra_approval_for_unattributed_changes=True,
        allowed_merge_methods=["squash"],
    )
    assert set(rule["parameters"]) == ruleset.RULESET_REVIEW_KEYS  # type: ignore[arg-type]
    assert rules.check("POST", RULESET_PATH, with_rules(rule)).allowed


def test_a_ruleset_may_hold_fewer_rules_and_no_conditions() -> None:
    body = with_rules({"type": "deletion"})
    del body["conditions"]
    assert rules.check("POST", RULESET_PATH, body).allowed


@pytest.mark.parametrize(
    "body",
    [
        {**live_ruleset(), "enforcement": "evaluate"},
        {**live_ruleset(), "enforcement": "disabled"},
        {**live_ruleset(), "enforcement": "ACTIVE"},
        {**live_ruleset(), "target": "tag"},
        {**live_ruleset(), "target": "push"},
        {key: v for key, v in live_ruleset().items() if key != "target"},
        {**live_ruleset(), "bypass_actors": [{"actor_id": 5, "actor_type": "Team"}]},
        {key: v for key, v in live_ruleset().items() if key != "bypass_actors"},
        {**live_ruleset(), "bypass_actors": None},
        {**live_ruleset(), "unknown": True},
        {
            **live_ruleset(),
            "conditions": {"ref_name": {"exclude": ["main"], "include": ["~ALL"]}},
        },
        {**live_ruleset(), "rules": []},
        {**live_ruleset(), "rules": "deletion"},
        {key: v for key, v in live_ruleset().items() if key != "rules"},
        with_rules({"type": ["deletion"]}),
        with_rules({"type": {"a": 1}}),
        with_rules({"type": "creation"}),
        with_rules({"type": "update"}),
        with_rules({"type": "deletion"}, "deletion"),
        with_rules({"type": "deletion", "parameters": {}}),
        with_rules({"type": "workflows", "parameters": {}}),
        with_rules(pull_request(0)),
        with_rules(pull_request(count=True)),
        with_rules(pull_request("1")),
        with_rules({"type": "pull_request"}),
        with_rules({"type": "pull_request", "parameters": [1]}),
        with_rules({**pull_request(1), "extra": 1}),
        with_rules(status_checks()),
        with_rules(status_checks({"context": "bazel"})),
        with_rules(status_checks({"context": "conclusion", "extra": 1})),
        with_rules(status_checks({"context": "conclusion"}, "bazel")),
        with_rules({"type": "required_status_checks"}),
        with_rules({"type": "required_status_checks", "parameters": {}}),
        with_rules(
            {
                "type": "required_status_checks",
                "parameters": {"required_status_checks": "conclusion"},
            }
        ),
        with_rules({"type": "required_status_checks", "parameters": 3}),
        with_rules({**status_checks({"context": "conclusion"}), "extra": 1}),
        with_rules(status_checks({"context": "conclusion", "integration_id": -1})),
        with_rules(status_checks({"context": "conclusion", "integration_id": 1})),
        with_rules(status_checks({"context": "conclusion", "integration_id": None})),
        with_rules(
            status_checks({"context": "conclusion", "integration_id": {"a": 1}})
        ),
        with_rules(
            status_checks(
                {"context": "conclusion", "integration_id": 15368},
                {"context": "conclusion", "integration_id": 7},
            )
        ),
        with_rules(pull_request(2)),
        with_rules(pull_request_with(require_code_owner_review=True)),
        with_rules(pull_request_with(require_code_owner_review=None)),
        with_rules(pull_request_with(require_code_owner_review=0)),
        with_rules(
            pull_request_with(
                required_reviewers=[
                    {
                        "minimum_approvals": 5,
                        "file_patterns": ["*"],
                        "reviewer": {"id": 1, "type": "Team"},
                    }
                ]
            )
        ),
        with_rules(pull_request_with(required_reviewers=None)),
        with_rules(pull_request_with(required_reviewers=0)),
        with_rules(pull_request_with(unknown_option=True)),
        with_rules(
            pull_request_with(
                dismissal_restriction={"enabled": True, "allowed_actors": []}
            )
        ),
        with_rules(pull_request_with(dismissal_restriction="x")),
        with_rules(pull_request_with(dismissal_restriction=None)),
        with_rules(
            pull_request_with(
                dismissal_restriction={"enabled": 0, "allowed_actors": []}
            )
        ),
        with_rules(
            pull_request_with(
                dismissal_restriction={"enabled": False, "allowed_actors": ["x"]}
            )
        ),
        with_rules(pull_request_with(dismissal_restriction={"enabled": False})),
        with_rules(
            pull_request_with(
                dismissal_restriction={"enabled": False, "allowed_actors": [], "x": 1}
            )
        ),
        with_rules(status_checks({"context": "conclusion", "integration_id": 15368.0})),
        with_rules(pull_request(10**9)),
        with_rules(pull_request_methods(["merge", "rebase"])),
        with_rules(pull_request_methods(["squash", "squash"])),
        with_rules(pull_request_methods(["rebase"])),
        with_rules(pull_request_methods([])),
        with_rules(pull_request_methods("squash")),
    ],
)
def test_other_ruleset_creates_are_refused(body: dict[str, object]) -> None:
    decision = rules.check("POST", RULESET_PATH, body)
    assert decision == rules.Decision(
        allowed=False, code="protection_weakening", path=RULESET_PATH
    )


@pytest.mark.parametrize(
    ("method", "path", "code"),
    [
        ("POST", "/orgs/tbhb-dev/rulesets", "protection_weakening"),
        ("POST", "/repos/tbhb-dev/widget/rulesets/7", "protection_weakening"),
        ("PUT", RULESET_PATH, "protection_weakening"),
        ("PUT", "/repos/tbhb-dev/widget/rulesets/7", "protection_weakening"),
        ("POST", "/repos/other-org/widget/rulesets", "foreign_owner"),
    ],
)
def test_the_create_rule_covers_only_a_repository_ruleset(
    method: str, path: str, code: str
) -> None:
    assert rules.check(method, path, live_ruleset()).code == code


@pytest.mark.parametrize(
    "methods", [["merge"], ["squash"], ["merge", "squash"], ["squash", "merge"]]
)
def test_a_ruleset_may_allow_merge_or_squash_or_both(methods: list[str]) -> None:
    assert rules.check(
        "POST", RULESET_PATH, with_rules(pull_request_methods(methods))
    ).allowed


def admin_modules() -> set[str]:
    return {name for name in sys.modules if name.startswith("tbhbdev.admin.")}


def test_policy_module_imports() -> None:
    with patch.dict(sys.modules), patch.object(tbhbdev, "admin", None, create=True):
        for name in admin_modules() | {"tbhbdev.admin"}:
            sys.modules.pop(name, None)
        package = "tbhbdev.admin.policy"
        loaded_paths = import_module(f"{package}.paths")
        assert admin_modules() == {package, loaded_paths.__name__}

        loaded_ruleset = import_module(f"{package}.ruleset")
        assert admin_modules() == {
            package,
            loaded_paths.__name__,
            loaded_ruleset.__name__,
        }
