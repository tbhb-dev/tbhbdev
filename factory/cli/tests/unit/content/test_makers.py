# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import pytest

from tbhbdev.content import makers
from tbhbdev.identity.trailers import ATTR_PAIR

CLAUDE = "LLM model=anthropic:opus"
CODEX = "LLM model=openai:gpt"
TOOL = "tbhbdev command=pr-create"


@pytest.mark.parametrize(
    ("commits", "providers", "why"),
    [
        ([[CLAUDE]], {"anthropic"}, None),
        ([[CODEX]], {"openai"}, None),
        ([[CLAUDE], [CODEX]], {"anthropic", "openai"}, None),
        ([[CLAUDE, CODEX]], {"anthropic", "openai"}, None),
        ([[CLAUDE, TOOL]], {"anthropic"}, None),
        ([[CLAUDE], []], {"anthropic"}, "commit 1 has no Generated-by trailer"),
        ([[TOOL]], set(), "commit 0 has no known provider in its Generated-by trailer"),
        (
            [["LLM model=opus"]],
            set(),
            "commit 0 has no known provider in its Generated-by trailer",
        ),
    ],
)
def test_builder_providers(
    commits: list[list[str]], providers: set[str], why: str | None
) -> None:
    read = {
        str(n): makers.generated(values, ATTR_PAIR.findall)
        for n, values in enumerate(commits)
    }
    assert makers.builder_providers(read) == (providers, why)
