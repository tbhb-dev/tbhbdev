# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Tests for pull request attribution schema vetting."""

import pytest

from tbhbdev.identity.commit import grammar
from tbhbdev.identity.trailers import PARTS, format_value, identity_key, llm_trailers
from tbhbdev.pull_request import attribution_schema
from tbhbdev.pull_request.description import with_part
from tbhbdev.testing import cue as cue_fixture
from tbhbdev.testing.builders.pr_draft_samples import GEN, OTHER

pr_cue = cue_fixture.pr_cue
pytestmark = pytest.mark.usefixtures("pr_cue")

KNOWN = {identity_key(GEN)}


def vet_rendered(body: str, resolvable: set[tuple[str, ...]]) -> None:
    attribution_schema.vet_rendered(llm_trailers(body), PARTS, resolvable)


def test_the_schema_refuses_a_line_that_matches_no_commit_or_run() -> None:
    line = f"Generated-by: {with_part(OTHER, 'build')}"
    with pytest.raises(SystemExit, match="matches no commit or recorded run"):
        vet_rendered(line + "\n", KNOWN)
    vet_rendered(line + "\n", KNOWN | {identity_key(OTHER)})


@pytest.mark.parametrize("value", [GEN, with_part(GEN, "draft")])
def test_the_schema_refuses_a_line_without_a_valid_part(value: str) -> None:
    with pytest.raises(SystemExit, match="needs a part from build, stack-parent"):
        vet_rendered(f"Assisted-by: {value}\n", KNOWN)


def test_the_schema_accepts_a_body_without_attribution() -> None:
    vet_rendered("## Why\nx\n", set())


@pytest.mark.parametrize(
    "value",
    [
        GEN,
        OTHER,
        format_value({"harness": "codex", "model": "a:m", "effort": "high"}),
        "LLM harness=nope;model=a:m",
        "LLM model=a:m",
        "LLM harness=codex;model=a:m;effort=huge",
        "LLM model=a:m;harness=codex",
        "LLM harness=codex;harness=codex;model=a:m",
        "LLM harness=codex;model=a:m extra=1",
        "LLM harness=codex;model=a:m;started_at=2026-13-01T00:00:00Z",
        "tbhbdev command=pr;version=1",
        "tbhbdev command=pr",
        "other harness=codex;model=a:m",
    ],
)
def test_the_schema_agrees_with_the_commit_grammar(value: str) -> None:
    accepted = not grammar.check_value(value)
    try:
        attribution_schema.vet_inputs([("Generated-by", value)], value)
    except SystemExit:
        assert not accepted
    else:
        assert accepted


def test_the_schema_refuses_a_malformed_posting_value() -> None:
    with pytest.raises(SystemExit, match="invalid LLM trailer: LLM model=a:m: posting"):
        attribution_schema.vet_inputs([("Generated-by", GEN)], "LLM model=a:m")
