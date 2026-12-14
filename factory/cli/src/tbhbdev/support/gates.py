# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Collect blockers from prerequisite checks."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


def blockers(checks: Iterable[tuple[bool, str]]) -> list[str]:
    """Return the reasons for failed checks in the order supplied."""
    return [reason for passed, reason in checks if not passed]
