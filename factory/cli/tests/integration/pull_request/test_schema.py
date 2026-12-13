import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).absolute().parents[5]
CLI = ROOT / "factory/cli"
SCHEMA = CLI / "schemas/pull-request.cue"
EXAMPLES = CLI / "schemas/testdata/pull-request"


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
