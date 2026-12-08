# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import re

JUSTIFICATION = re.compile(
    r"^Dependency:[ \t]+`?([^\s`]+)`?[ \t]+[—-][ \t]+\S", re.MULTILINE
)


def unjustified(added: list[str], body: str) -> list[str]:
    """List the added dependencies that the pull request body does not justify."""
    justified = set(JUSTIFICATION.findall(body))
    return [name for name in added if name not in justified]
