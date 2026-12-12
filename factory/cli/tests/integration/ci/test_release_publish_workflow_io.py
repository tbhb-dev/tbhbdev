"""Check how the release job creates and gates the draft."""

from pathlib import Path

import yaml

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)


def _release_upload_script() -> str:
    path = WORKSPACE / ".github/workflows/ci.yml"
    steps = yaml.safe_load(path.read_text())["jobs"]["release-publish"]["steps"]
    step = next(s for s in steps if s.get("name") == "Upload the draft and gate it")
    return str(step["run"])


def test_release_publish_checks_the_draft_target_before_uploading() -> None:
    run = _release_upload_script()
    check = run.find("targetCommitish")
    upload = run.find("gh release upload")
    assert 0 <= check < upload
    # The mismatch path fails the step before any upload.
    guard = run[check:upload]
    assert "$GITHUB_SHA" in guard
    assert "exit 1" in guard


def test_release_publish_creates_the_draft_through_content() -> None:
    run = _release_upload_script()
    command = (
        'release draft "$VERSION" --repo "$GITHUB_REPOSITORY" --commit "$GITHUB_SHA"'
    )
    assert "//factory/cli/cmd/tbhbdev-next-ci --" in run
    assert command in run
    assert "gh release create" not in run
