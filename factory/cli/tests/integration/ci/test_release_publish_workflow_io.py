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


def test_host_health_release_rehearses_before_it_publishes() -> None:
    path = WORKSPACE / ".github/workflows/ci.yml"
    job = yaml.safe_load(path.read_text())["jobs"]["host-health-release"]
    assert job["if"] == (
        "github.event_name == 'workflow_dispatch' && github.ref == 'refs/heads/main'"
    )
    steps = {s["name"]: s for s in job["steps"]}
    build = str(steps["Build the assets and check their checksums"]["run"])
    assert "//factory/host-health:release_assets" in build
    assert "sha256sum --check" in build
    for name in ("Check the tag", "Upload the draft"):
        assert steps[name]["if"] == "env.PUBLISH == 'true'"
    upload = str(steps["Upload the draft"]["run"])
    guard = upload[upload.index("targetCommitish") : upload.index("gh release upload")]
    assert "$GITHUB_SHA" in guard
    assert "exit 1" in guard
    assert '--target "$GITHUB_SHA"' in upload
    publish = steps["Tag and publish"]
    assert "env.PUBLISH == 'true'" in str(publish["if"])
    assert "git push origin" in str(publish["run"])
