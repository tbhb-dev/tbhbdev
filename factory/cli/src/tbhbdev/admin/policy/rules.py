"""Pure, default-deny REST policy. No policy check performs I/O."""

import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from tbhbdev.admin.policy import deployment, graphql, ruleset, webhook
from tbhbdev.admin.policy.paths import ORG, SELF_REPOSITORY
from tbhbdev.admin.policy.paths import PART as _PART
from tbhbdev.admin.policy.paths import REPO as _REPO
lazy from tbhbdev.support.json import JSON

METHODS = frozenset({"GET", "POST", "PUT", "PATCH", "DELETE"})
OWNER = "tbhb-dev"
OWNED = re.compile(rf"/(?:repos|orgs)/({_PART})(?:/|$)")
REVIEW = re.compile(rf"{_REPO}/pulls/[0-9]+/reviews(?:/|$)")
MERGE = re.compile(rf"{_REPO}/pulls/[0-9]+/merge")
PACKAGES = re.compile(rf"{ORG}/packages(?:/{_PART})*")
# A POST also needs the body that webhook.accepted passes. Editing stays denied.
ORG_HOOKS = {
    "GET": re.compile(rf"{ORG}/hooks"),
    "POST": re.compile(rf"{ORG}/hooks"),
    "DELETE": re.compile(rf"{ORG}/hooks/[0-9]+"),
}
FORK_APPROVAL = "/actions/permissions/fork-pr-contributor-approval"
FORK_PERMISSIONS = {
    f"/repos/{OWNER}/afakt{FORK_APPROVAL}": "administration",
    f"/orgs/{OWNER}{FORK_APPROVAL}": "organization_administration",
}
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
    (rf"{_REPO}/actions/runs/[0-9]+/cancel", "actions"),
    (rf"{_REPO}/environments(?:/{_PART})?", "administration"),
    (deployment.MAIN_BRANCH_POLICIES.pattern, "administration"),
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


def visibility_refusal(path: str, body: JSON) -> bool:
    """Allow public and private repository settings and guard other writes."""
    visibility = str(body.get("visibility")).lower()
    private = body.get("private")
    if REPO_SETTINGS.fullmatch(path):
        return ("private" in body and not isinstance(private, bool)) or (
            "visibility" in body and visibility not in {"public", "private"}
        )
    return visibility == "public" or private is False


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
    if visibility_refusal(path, body):
        return "public_visibility"
    if path in FORK_PERMISSIONS and body != {
        "approval_policy": "all_external_contributors"
    }:
        return "protection_weakening"
    if unsafe_setting(path, body) or (
        ("/rulesets" in path or "/protection" in path)
        and not ruleset.protection(method, path, body, release_app_id)
    ):
        return "protection_weakening"
    return ""


def explicit_refusal(
    method: str,
    path: str,
    body: JSON | None,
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
        method, path, body or {}, protected, release_app_id
    ) or deployment.deployment_refusal(method, path, body)


def permission_for(method: str, path: str) -> str:
    if path in FORK_PERMISSIONS and method in {"GET", "PUT"}:
        return FORK_PERMISSIONS[path]
    if (hooks := ORG_HOOKS.get(method)) and hooks.fullmatch(path):
        return "organization_hooks"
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
    code = explicit_refusal(method, canonical, body, protected, release_app_id)
    if code:
        return Decision(allowed=False, code=code, path=canonical)
    permission = permission_for(method, canonical)
    if not permission:
        return Decision(allowed=False, code="endpoint_denied", path=canonical)
    if (
        method == "POST"
        and permission == "organization_hooks"
        and not webhook.accepted(payload)
    ):
        return Decision(allowed=False, code="invalid_body", path=canonical)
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
