"""Pure, default-deny REST policy. No policy check performs I/O."""

import re
from dataclasses import dataclass
from typing import cast
from urllib.parse import unquote, urlsplit

from tbhbdev.admin.policy import graphql, ruleset
from tbhbdev.admin.policy.paths import PART as _PART
from tbhbdev.admin.policy.paths import REPO as _REPO
lazy from tbhbdev.support.json import JSON

METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
OWNER = "tbhb-dev"
SELF_REPOSITORY = "tbhb-dev/tbhbdev"
ORG = rf"/orgs/{_PART}"
OWNED = re.compile(rf"/(?:repos|orgs)/({_PART})(?:/|$)")
REVIEW = re.compile(rf"{_REPO}/pulls/[0-9]+/reviews(?:/|$)")
MERGE = re.compile(rf"{_REPO}/pulls/[0-9]+/merge")
ENVIRONMENT = re.compile(rf"{_REPO}/environments/{_PART}")
RELEASE_ENVIRONMENT = f"/repos/{SELF_REPOSITORY}/environments/go-module-release"
# Environments that deploy from main alone and need no reviewer.
MAIN_ONLY_ENVIRONMENT = re.compile(
    rf"/repos/{SELF_REPOSITORY}/environments/go-(?:module-release|vanity-(?:staging|production))"
)
VANITY_BRANCH_POLICIES = re.compile(
    rf"/repos/{SELF_REPOSITORY}/environments/go-vanity-(?:staging|production)"
    r"/deployment-branch-policies"
)
MAIN_BRANCH_BODIES = ({"name": "main"}, {"name": "main", "type": "branch"})
SHARED = re.compile(
    rf"{ORG}/actions/(?:secrets/{_PART}|variables(?:/{_PART})?|runner-groups(?:/[0-9]+)?)"
)
PACKAGES = re.compile(rf"{ORG}/packages(?:/{_PART})*")
ORG_REPOS = re.compile(rf"{ORG}/repos")
RUNNER_GROUP = re.compile(rf"{ORG}/actions/runner-groups/[0-9]+")
RUNNER_REPOS = re.compile(
    rf"{ORG}/actions/runner-groups/[0-9]+/repositories(?:/[0-9]+)?"
)
RUNNER_MOVE = re.compile(rf"{ORG}/actions/runner-groups/[0-9]+/runners(?:/[0-9]+)?")
REPO_SETTINGS = re.compile(rf"{_REPO}|{ORG}/repos")
# The mutant that swaps a-z for A-Z survives: IGNORECASE makes them one set.
ROUTABLE = re.compile(r"/[a-z0-9_./-]+", re.IGNORECASE | re.ASCII)  # pragma: no mutate
PAID = frozenset(
    {"billing", "copilot", "codespaces", "hosted-runners", "larger-runners"}
)
MEMBERSHIP = frozenset(
    {
        "members",
        "memberships",
        "outside_collaborators",
        "collaborators",
        "invitations",
        "teams",
        "role",
        "roles",
        "organization-roles",
        "repository-roles",
        "custom-repository-roles",
        "custom-roles",
    }
)
SETTINGS = frozenset(
    {
        "name",
        "description",
        "homepage",
        "private",
        "visibility",
        "has_issues",
        "has_projects",
        "has_wiki",
        "is_template",
        "allow_squash_merge",
        "allow_merge_commit",
        "allow_rebase_merge",
        "allow_auto_merge",
        "delete_branch_on_merge",
        "archived",
        "web_commit_signoff_required",
    }
)
# Every expression is anchored by fullmatch. Unknown descendants stay denied.
FAMILIES = (
    (rf"{_REPO}", "administration"),
    (rf"{ORG}", "organization_administration"),
    (rf"{ORG}/repos", "administration"),
    (rf"{_REPO}/rulesets(?:/[0-9]+)?", "administration"),
    (rf"{ORG}/rulesets(?:/[0-9]+)?", "organization_administration"),
    (rf"{_REPO}/branches/{_PART}/protection(?:/{_PART})?", "administration"),
    (rf"{_REPO}/actions/secrets(?:/{_PART})?(?:/public-key)?", "secrets"),
    (
        rf"{ORG}/actions/secrets(?:/{_PART})?(?:/public-key|/repositories(?:/[0-9]+)?)?",
        "organization_secrets",
    ),
    (
        rf"{ORG}/actions/variables(?:/{_PART})?(?:/repositories(?:/[0-9]+)?)?",
        "organization_actions_variables",
    ),
    (rf"{_REPO}/actions/variables(?:/{_PART})?", "actions_variables"),
    (rf"{_REPO}/actions/runs/[0-9]+/rerun-failed-jobs", "actions"),
    (rf"{_REPO}/environments(?:/{_PART})?", "administration"),
    (VANITY_BRANCH_POLICIES.pattern, "administration"),
    # GitHub refuses ``secrets`` and ``actions_variables`` on environment paths.
    (rf"{_REPO}/environments/{_PART}/secrets(?:/{_PART})?", "environments"),
    (rf"{_REPO}/environments/{_PART}/variables(?:/{_PART})?", "environments"),
    (
        rf"{_REPO}/actions/runners(?:/[0-9]+)?",
        "administration",
    ),
    (
        rf"{ORG}/actions/runners(?:/[0-9]+)?",
        "organization_self_hosted_runners",
    ),
    (
        rf"{ORG}/actions/runner-groups(?:/[0-9]+)?(?:/(?:repositories|runners)(?:/[0-9]+)?)?",
        "organization_self_hosted_runners",
    ),
    # Webhook endpoints are absent until a rule can check config.url (egress).
    (rf"{_REPO}/properties/values", "custom_properties"),
    (
        rf"{ORG}/properties/(?:schema(?:/{_PART})?|values)",
        "organization_custom_properties",
    ),
    (rf"{ORG}/issue-types(?:/[0-9]+)?", "organization_issue_types"),
    (rf"{ORG}/issue-fields(?:/[0-9]+)?", "organization_issue_fields"),
    # Only a GET reaches these: explicit_refusal refuses a paid write first.
    (rf"{ORG}/settings/billing(?:/{_PART})*", "organization_administration"),
    (rf"{ORG}/copilot(?:/{_PART})*", "organization_copilot_seat_management"),
    (rf"{ORG}/codespaces(?:/{_PART})*", "organization_codespaces"),
    (
        rf"{ORG}/actions/(?:hosted|larger)-runners(?:/{_PART})*",
        "organization_self_hosted_runners",
    ),
    # Only a GET reaches these: explicit_refusal refuses every other method.
    (rf"{ORG}/packages(?:/container/{_PART}(?:/versions)?)?", "packages"),
    (rf"{_REPO}/contents(?:/{_PART})*", "contents"),
    (
        rf"{_REPO}/pulls(?:/[0-9]+)?(?:/(?:reviews|comments|requested_reviewers)(?:/[0-9]+)?)?",
        "pull_requests",
    ),
)


@dataclass(frozen=True)
class Decision:
    allowed: bool
    code: str
    path: str
    permission: str = ""


def normalize(  # Reject each ambiguous routing form.
    path: str, *, fold: bool = True
) -> str:
    """Canonical ASCII path, lowercase unless ``fold`` is false.

    A query string is dropped. Reject encodings that can change routing.
    """
    try:
        parsed = urlsplit(path)
    except ValueError:
        return ""
    if path != path.strip():
        return ""
    if parsed.scheme or parsed.netloc or parsed.fragment:
        return ""
    raw = parsed.path.removesuffix("/")
    decoded = unquote(raw)
    if not ROUTABLE.fullmatch(decoded):
        return ""
    if raw.count("/") != decoded.count("/") or any(
        part in {".", "..", ""} for part in decoded.split("/")[1:]
    ):
        return ""
    return decoded.lower() if fold else decoded


def fields(body: object) -> set[str]:
    """All nested field names, for rules that apply even inside objects."""
    if isinstance(body, dict):
        mapping: JSON = body
        return {k.lower() for k in mapping} | set().union(
            *(fields(v) for v in mapping.values())
        )
    if isinstance(body, list):
        items: list[object] = body
        return set().union(*(fields(v) for v in items))
    return set()


def visibility_refusal(method: str, path: str, body: JSON) -> bool:
    """Public repositories are refused, and a new one must say it is private."""
    visibility = str(body.get("visibility")).lower()
    private = body.get("private")
    if visibility == "public" or private is False:
        return True
    if REPO_SETTINGS.fullmatch(path) and (
        ("private" in body and private is not True)
        or ("visibility" in body and visibility != "private")
    ):
        return True
    explicit = private is True or visibility == "private"
    return method == "POST" and bool(ORG_REPOS.fullmatch(path)) and not explicit


def unsafe_setting(path: str, body: JSON) -> bool:
    """A new default branch or auto-merge would route around the merge flow."""
    return bool(REPO_SETTINGS.fullmatch(path)) and (
        "default_branch" in body
        or bool(body.get("allow_auto_merge"))
        or (
            "web_commit_signoff_required" in body
            and not body["web_commit_signoff_required"]
        )
    )


def repository_removal(
    method: str,
    path: str,
    body: JSON,
    protected: frozenset[str] | None,
) -> bool:
    if re.fullmatch(rf"{_REPO}/transfer", path):
        return True
    if not re.fullmatch(_REPO, path):
        return False
    if method == "DELETE":
        return True
    if "archived" not in body:
        return False
    repo = path.removeprefix("/repos/")
    return (
        method != "PATCH"
        or body["archived"] is not True
        or len(body) != 1
        or protected is None
        or repo == SELF_REPOSITORY
        or repo in protected
    )


def write_refusal(
    method: str,
    path: str,
    body: JSON,
    protected: frozenset[str] | None,
    release_app_id: int | None,
) -> str:
    if set(path.split("/")) & MEMBERSHIP or fields(body) & {
        "role",
        "permission",
        "permissions",
        "team_id",
    }:
        return "membership_change"
    if repository_removal(method, path, body, protected):
        return "repository_removal"
    if visibility_refusal(method, path, body):
        return "public_visibility"
    if unsafe_setting(path, body) or (
        ("/rulesets" in path or "/protection" in path)
        and not ruleset.protection(method, path, body, release_app_id)
    ):
        return "protection_weakening"
    return ""


REVIEWER_KEYS = {"type", "id"}
REVIEWER_TYPES = {"User", "Team"}


def valid_reviewer(item: object) -> bool:
    """A reviewer is a User or Team with a positive integer id (not a bool)."""
    if not isinstance(item, dict):
        return False
    reviewer: JSON = item
    number = reviewer.get("id")
    return (
        reviewer.keys() == REVIEWER_KEYS
        and isinstance(reviewer["type"], str)
        and reviewer["type"] in REVIEWER_TYPES
        and isinstance(number, int)
        and not isinstance(number, bool)
        and number > 0
    )


def safe_branch_policy(value: object, *, custom: bool = False) -> bool:
    """Compare by identity, because ``1 == True`` and ``0 == False`` in Python."""
    if not isinstance(value, dict):
        return False
    mapping: JSON = value
    return (
        mapping.keys() == {"protected_branches", "custom_branch_policies"}
        and mapping["protected_branches"] is (not custom)
        and mapping["custom_branch_policies"] is custom
    )


def weakens_environment(method: str, path: str, body: JSON) -> bool:
    """Only a PUT that states every guard, safely, passes.

    Who the reviewers are can't be judged here, because the policy performs no
    I/O. The request layer compares them with the existing environment.
    """
    reviewers: object = body.get("reviewers")
    if method != "PUT" or body.get("can_admins_bypass") is not False:
        return True
    branches = body.get("deployment_branch_policy")
    if MAIN_ONLY_ENVIRONMENT.fullmatch(path) and reviewers == []:
        return body.keys() != {
            "reviewers",
            "can_admins_bypass",
            "deployment_branch_policy",
        } or not safe_branch_policy(branches, custom=True)
    if not isinstance(reviewers, list) or not reviewers:
        return True
    items: list[object] = reviewers
    return (
        not all(valid_reviewer(item) for item in items)
        or "wait_timer" in body
        or body.get("prevent_self_review") is not True
        or not safe_branch_policy(branches)
    )


def requested_reviewers(body: JSON) -> frozenset[tuple[str, int]]:
    """Reviewers of a body that weakens_environment already accepted."""
    # The cast string has no runtime effect, so mutating it changes nothing.
    items = cast("list[JSON]", body["reviewers"])  # pragma: no mutate
    return frozenset((str(item["type"]), int(str(item["id"]))) for item in items)


def runner_group_broad(method: str, path: str, body: JSON) -> bool:
    """A new runner group defaults to every repository and every workflow."""
    created = method == "POST" and path.endswith("/runner-groups")
    return (
        bool(body.get("allows_public_repositories"))
        or "selected_workflows" in body
        or (
            "restricted_to_workflows" in body
            and body["restricted_to_workflows"] is not True
        )
        or (created and body.get("restricted_to_workflows") is not True)
    )


def sharing_refusal(method: str, path: str, body: JSON) -> str:
    """Refuse broad organization sharing of secrets, variables, and runners."""
    if not SHARED.fullmatch(path):
        return ""
    if runner_group_broad(method, path, body):
        return "broad_visibility"
    created = method == "POST" and path.endswith("/runner-groups")
    if "visibility" not in body and not created:
        return ""
    if str(body.get("visibility")).lower() != "selected":
        return "broad_visibility"
    return ""


def deployment_refusal(method: str, path: str, body: JSON) -> str:
    """Refuse environment changes that drop protection and broad org sharing.

    Moving a runner between groups widens who can use it, so it is refused, and
    so is deleting a group, which moves its runners to the default group.
    Changing a group's repositories is refused too, because the tool can't tell
    whether an existing group admits public repositories or any workflow.
    Removing a repository narrows the group and passes. A GET never gets here.
    """
    if ENVIRONMENT.fullmatch(path) and weakens_environment(method, path, body):
        return "protection_weakening"
    if (
        VANITY_BRANCH_POLICIES.fullmatch(path)
        and method != "GET"
        and not (method == "POST" and body in MAIN_BRANCH_BODIES)
    ):
        return "endpoint_denied"
    if (
        RUNNER_MOVE.fullmatch(path)
        or (method == "DELETE" and RUNNER_GROUP.fullmatch(path))
        or (method != "DELETE" and RUNNER_REPOS.fullmatch(path))
    ):
        return "broad_visibility"
    return sharing_refusal(method, path, body)


def explicit_refusal(
    method: str,
    path: str,
    body: JSON,
    protected: frozenset[str] | None,
    release_app_id: int | None,
) -> str:
    if (
        method == "DELETE"
        and re.fullmatch(rf"{ORG}/issue-(?:types|fields)(?:/[0-9]+)?", path)
    ) or (method != "GET" and PACKAGES.fullmatch(path)):
        return "endpoint_denied"
    if (method != "GET" and set(path.split("/")) & PAID) or (
        "security_and_analysis" in fields(body)
    ):
        return "paid_feature"
    if fields(body) & {"actions_spending_limit", "spending_limit", "use_static_ip"}:
        return "paid_feature"
    if MERGE.fullmatch(path) or (method != "GET" and REVIEW.match(path)):
        return "approval_or_merge"
    if method == "GET":
        return ""
    return write_refusal(
        method, path, body, protected, release_app_id
    ) or deployment_refusal(method, path, body)


def permission_for(path: str) -> str:
    for pattern, permission in FAMILIES:
        if re.fullmatch(pattern, path):
            return permission
    return ""


def _graphql_decision(method: str, canonical: str, payload: JSON) -> Decision:
    if method != "POST":
        return Decision(allowed=False, code="endpoint_denied", path=canonical)
    allowed, code = graphql.check(OWNER, payload)
    return Decision(
        allowed=allowed,
        code=code,
        path=canonical,
        permission="organization_projects" if allowed else "",
    )


def check(  # noqa: PLR0911  # Ordered default-deny decisions.
    method: str,
    path: str,
    body: object = None,
    *,
    protected: frozenset[str] | None = frozenset(),
    release_app_id: int | None = None,
) -> Decision:
    """Return a policy decision, using a verified release App ID when available."""
    canonical = normalize(path)
    if not canonical:
        return Decision(allowed=False, code="ambiguous_path", path="")
    if method not in METHODS:
        return Decision(allowed=False, code="invalid_method", path=canonical)
    if body is not None and not isinstance(body, dict):
        return Decision(allowed=False, code="invalid_body", path=canonical)
    owner = OWNED.match(canonical)
    if owner and owner[1] != OWNER:
        return Decision(allowed=False, code="foreign_owner", path=canonical)
    payload: JSON = body or {}
    if canonical == "/graphql":
        return _graphql_decision(method, canonical, payload)
    code = explicit_refusal(method, canonical, payload, protected, release_app_id)
    if code:
        return Decision(allowed=False, code=code, path=canonical)
    permission = permission_for(canonical)
    if not permission:
        return Decision(allowed=False, code="endpoint_denied", path=canonical)
    if (
        method != "GET"
        and re.fullmatch(_REPO, canonical)
        and not payload.keys() <= SETTINGS
    ):
        return Decision(allowed=False, code="unknown_setting", path=canonical)
    if (
        method != "GET"
        and re.fullmatch(ORG, canonical)
        and not payload.keys()
        <= {"name", "description", "company", "blog", "email", "location"}
    ):
        return Decision(allowed=False, code="unknown_setting", path=canonical)
    return Decision(allowed=True, code="allowed", path=canonical, permission=permission)
