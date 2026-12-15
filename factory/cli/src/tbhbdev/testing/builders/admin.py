# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Example GitHub administrative payloads for policy and request tests."""

SAFE_ENVIRONMENT: dict[str, object] = {
    "reviewers": [{"type": "User", "id": 1}],
    "can_admins_bypass": False,
    "prevent_self_review": True,
    "deployment_branch_policy": {
        "protected_branches": True,
        "custom_branch_policies": False,
    },
}
