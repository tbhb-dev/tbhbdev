"""Pure policy for environments, runner groups, and organization sharing."""

import json
import re
from typing import cast

from tbhbdev.admin.policy.paths import ORG, SELF_REPOSITORY
from tbhbdev.admin.policy.paths import PART as _PART
from tbhbdev.admin.policy.paths import REPO as _REPO
lazy from tbhbdev.support.json import JSON

ENVIRONMENT = re.compile(rf"{_REPO}/environments/{_PART}")
RELEASE_ENVIRONMENT = f"/repos/{SELF_REPOSITORY}/environments/go-module-release"
AFAKT_PREVIEWS = "/repos/tbhb-dev/afakt/environments/cloudflare-previews"
AFAKT_RENOVATE_APPROVAL = "/repos/tbhb-dev/afakt/environments/renovate-approval"
VANITY = rf"/repos/{SELF_REPOSITORY}/environments/go-vanity-(?:staging|production)"
MAIN_ONLY_ENVIRONMENT = re.compile(
    rf"{RELEASE_ENVIRONMENT}|{VANITY}|{AFAKT_PREVIEWS}|{AFAKT_RENOVATE_APPROVAL}"
)
MAIN_BRANCH_POLICIES = re.compile(
    rf"(?:{VANITY}|{AFAKT_PREVIEWS}|{AFAKT_RENOVATE_APPROVAL})/deployment-branch-policies"
)
ENVIRONMENT_SECRET = re.compile(rf"({ENVIRONMENT.pattern})/secrets(?:/({_PART}))?")
PREVIEW_SECRETS = {
    "cloudflare_api_token_storybook",
    "cloudflare_api_token_docs",
    "cloudflare_api_token_docs_latest",
    "cloudflare_api_token_storybook_latest",
    "cloudflare_account_id",
}
RENOVATE_APPROVAL_SECRETS = {"pin_approver_client_id", "pin_approver_private_key"}
MAIN_BRANCH_BODIES = ({"name": "main"}, {"name": "main", "type": "branch"})
SHARED = re.compile(
    rf"{ORG}/actions/(?:secrets/{_PART}|variables(?:/{_PART})?|runner-groups(?:/[0-9]+)?)"
)
AFAKT_ID = 1500063928
AFAKT_GROUP = "/orgs/tbhb-dev/actions/runner-groups/8"
AFAKT_REPOS = f"{AFAKT_GROUP}/repositories"
AFAKT_WORKFLOW = re.compile(
    r"tbhb-dev/afakt/\.github/workflows/[A-Za-z0-9_.-]+\.ya?ml@refs/heads/main"
)
RUNNER_GROUP = re.compile(rf"{ORG}/actions/runner-groups/[0-9]+")
RUNNER_REPOS = re.compile(
    rf"{ORG}/actions/runner-groups/[0-9]+/repositories(?:/[0-9]+)?"
)
RUNNER_MOVE = re.compile(rf"{ORG}/actions/runner-groups/[0-9]+/runners(?:/[0-9]+)?")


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
    if (
        path == AFAKT_RENOVATE_APPROVAL
        or not isinstance(reviewers, list)
        or not reviewers
    ):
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


def afakt_runner_patch(method: str, path: str, body: object) -> bool:
    return (
        method == "PATCH"
        and bool(RUNNER_GROUP.fullmatch(path))
        and isinstance(body, dict)
        and (
            body.get("allows_public_repositories", False) is not False
            or "selected_workflows" in body
            or "selected_repository_ids" in body
        )
    )


def afakt_ids(ids: object) -> bool:
    return isinstance(ids, list) and ids == [AFAKT_ID] and isinstance(ids[0], int)


def afakt_repository_put(method: str, path: str, body: object) -> bool:
    if method != "PUT":
        return False
    if path == f"{AFAKT_REPOS}/{AFAKT_ID}":
        return body is None
    return (
        path == AFAKT_REPOS
        and isinstance(body, dict)
        and len(body) == 1
        and afakt_ids(body.get("selected_repository_ids"))
    )


def afakt_group(group: str, body: object) -> bool:
    """Only a PATCH with statically checked workflows can replace the live list."""
    try:
        data = json.loads(group)
    except ValueError, RecursionError:
        return False
    return (
        isinstance(data, dict)
        and data.get("visibility") == "selected"
        and (
            (isinstance(body, dict) and "selected_workflows" in body)
            or (
                data.get("restricted_to_workflows") is True
                and afakt_workflows(data.get("selected_workflows"))
            )
        )
    )


def afakt_only(text: str, *, adding: bool) -> bool:
    """An additive PUT can also start from a verified empty group."""
    try:
        match json.loads(text):
            case {"total_count": int(count), "repositories": []}:
                return adding and not isinstance(count, bool) and count == 0
            case {"total_count": int(count), "repositories": [{"id": int(repo_id)}]}:
                return (
                    not isinstance(count, bool) and count == 1 and repo_id == AFAKT_ID
                )
    except ValueError, RecursionError:
        return False
    return False


def afakt_workflows(value: object) -> bool:
    if not isinstance(value, list) or not value:
        return False
    workflows: list[object] = value
    return all(
        isinstance(item, str) and AFAKT_WORKFLOW.fullmatch(item) for item in workflows
    )


def runner_group_broad(method: str, path: str, body: JSON) -> bool:
    """A new runner group defaults to every repository and every workflow."""
    created = method == "POST" and path.endswith("/runner-groups")
    selecting = "selected_workflows" in body
    if afakt_runner_patch(method, path, body):
        if "selected_repository_ids" in body or not isinstance(
            body.get("allows_public_repositories", False), bool
        ):
            return True
    elif body.get("allows_public_repositories") or selecting:
        ids = body.get("selected_repository_ids")
        if not (
            created
            and path.endswith("/actions/runner-groups")
            and body.get("allows_public_repositories") is True
            and body.get("visibility") == "selected"
            and afakt_ids(ids)
        ):
            return True
    requires_restriction = created or selecting or "restricted_to_workflows" in body
    if requires_restriction and body.get("restricted_to_workflows") is not True:
        return True
    return selecting and not afakt_workflows(body["selected_workflows"])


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


def refuses_environment_secret(method: str, path: str) -> bool:
    if not (secret := ENVIRONMENT_SECRET.fullmatch(path)):
        return False
    environment, name = secret.groups()
    if environment == AFAKT_RENOVATE_APPROVAL:
        return method != "PUT" or name not in RENOVATE_APPROVAL_SECRETS
    if name in RENOVATE_APPROVAL_SECRETS:
        return True
    return (
        environment == AFAKT_PREVIEWS
        and name is not None
        and (method != "PUT" or name not in PREVIEW_SECRETS)
    )


def deployment_refusal(method: str, path: str, body: JSON | None) -> str:
    """Refuse environment changes that drop protection and broad org sharing.

    Moving a runner between groups widens who can use it, so it is refused, and
    so is deleting a group, which moves its runners to the default group.
    Only the two afakt repository PUTs can pass the live scope check.
    Removing a repository narrows the group and passes. A GET never gets here.
    """
    if refuses_environment_secret(method, path):
        return "endpoint_denied"
    if ENVIRONMENT.fullmatch(path) and weakens_environment(method, path, body or {}):
        return "protection_weakening"
    if (
        MAIN_BRANCH_POLICIES.fullmatch(path)
        and method != "GET"
        and not (method == "POST" and body in MAIN_BRANCH_BODIES)
    ):
        return "endpoint_denied"
    if (
        RUNNER_MOVE.fullmatch(path)
        or (method == "DELETE" and RUNNER_GROUP.fullmatch(path))
        or (
            method != "DELETE"
            and RUNNER_REPOS.fullmatch(path)
            and not afakt_repository_put(method, path, body)
        )
    ):
        return "broad_visibility"
    return sharing_refusal(method, path, body or {})
