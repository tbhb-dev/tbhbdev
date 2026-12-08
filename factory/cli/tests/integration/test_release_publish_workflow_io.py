"""Check the release-publish job guards the draft before it uploads."""

from pathlib import Path

import yaml

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)


def test_release_publish_checks_the_draft_target_before_uploading() -> None:
    path = WORKSPACE / ".github/workflows/ci.yml"
    steps = yaml.safe_load(path.read_text())["jobs"]["release-publish"]["steps"]
    step = next(s for s in steps if s.get("name") == "Upload the draft and gate it")
    run = str(step["run"])
    check = run.find("targetCommitish")
    upload = run.find("gh release upload")
    assert 0 <= check < upload
    # The mismatch path fails the step before any upload.
    guard = run[check:upload]
    assert "$GITHUB_SHA" in guard
    assert "exit 1" in guard
