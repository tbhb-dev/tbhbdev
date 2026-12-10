import json
import re
import subprocess
import tomllib
from pathlib import Path
from typing import cast

import pytest

ROOT = Path(__file__).absolute().parents[5]
CLI = ROOT / "factory/cli"
SCHEMA = CLI / "src/tbhbdev/schemas/pull-request.cue"
EXAMPLES = CLI / "schemas/testdata/pull-request"


def test_packaged_schema_matches_source() -> None:
    assert SCHEMA.read_bytes() == (CLI / "schemas/pull-request.cue").read_bytes()


@pytest.mark.parametrize(
    "definition",
    ["PRDraft", "PRAttributionInputs", "PRRenderedAttribution", "PRMergeCandidate"],
)
@pytest.mark.parametrize("expected", ["valid", "invalid"])
def test_shared_examples(definition: str, expected: str, tmp_path: Path) -> None:
    cases = sorted((EXAMPLES / definition).glob(f"{expected}-*.json"))
    assert cases
    for case in cases:
        done = subprocess.run(
            ["cue", "vet", "-c", "-d", f"#{definition}", str(SCHEMA), str(case)],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=False,
            timeout=10,
        )
        assert (done.returncode == 0) is (expected == "valid"), (
            case.name,
            done.stderr,
        )


def test_template_matches_draft_policy(tmp_path: Path) -> None:
    policy = tomllib.loads((ROOT / ".github/pull-request-sections.toml").read_text())
    template = (ROOT / ".github/PULL_REQUEST_TEMPLATE.md").read_text()
    guidance = re.findall(
        r"^## (.+)\n\n<!-- (Required|Optional), at most (\d+) words",
        template,
        re.MULTILINE,
    )
    assert [heading for heading, _, _ in guidance] == re.findall(
        r"^## (.+)$", template, re.MULTILINE
    )
    assert policy["section"] == [
        {"heading": heading, "required": status == "Required", "max_words": int(cap)}
        for heading, status, cap in guidance
    ]
    draft = cast(
        "dict[str, object]",
        json.loads((EXAMPLES / "PRDraft/valid-worktree-policy.json").read_text()),
    )
    draft["policy"] = policy["section"]
    draft["sections"] = [
        {"heading": heading, "line": line, "has_content": True, "words": int(cap)}
        for line, (heading, _, cap) in enumerate(guidance, 2)
    ]
    done = subprocess.run(
        ["cue", "vet", "-c", "-d", "#PRDraft", str(SCHEMA), "json:", "-"],
        cwd=tmp_path,
        input=json.dumps(draft),
        capture_output=True,
        text=True,
        check=False,
        timeout=10,
    )
    assert done.returncode == 0, done.stderr
