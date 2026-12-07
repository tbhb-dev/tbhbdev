# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""GitHub repository name validation."""

import re

# An owner can't start with a dot. A repository name can, as in ``.github``, but
# can't be ``.`` or ``..``, which would climb out of the endpoint path.
_REPO = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9_.-]*/(?!\.{1,2}\Z)[A-Za-z0-9_.-]+")


def valid_repo(name: str) -> bool:
    """Whether NAME is ``owner/name`` with characters GitHub allows."""
    return _REPO.fullmatch(name) is not None
