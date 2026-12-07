# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Verify Conventional Commit titles before publishing pull requests."""

from typing import TYPE_CHECKING

from tbhbdev.support import tools

if TYPE_CHECKING:
    from pathlib import Path

# A merge appends " (#N)" and the header must fit 72; 64 leaves room
# for a pull request number of up to four digits.
MAX_TITLE = 72 - len(" (#9999)")


def title_problems(
    title: str, limit: int = MAX_TITLE, *, cwd: Path | None = None
) -> list[str]:
    """Why a title is not a Conventional Commit header that fits limit."""
    done = tools.run(
        [tools.find_tool(tools.COG, cwd=cwd), "verify", "--file", "-"],
        cwd=cwd or tools.root(),
        stdin=title,
    )
    problems = []
    if len(title) > limit:
        problems.append(f"title is {len(title)} characters; the limit is {limit}")
    if done.returncode != 0:
        why = " ".join(done.stderr.split())
        problems.append(
            f"title is not a Conventional Commit header (cog verify): {why}"
        )
    return problems
