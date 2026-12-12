"""Check the release-publish job guards the draft before it uploads."""

from pathlib import Path

import yaml

WORKSPACE = next(
    parent.parent
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)


def _condition(job: dict[str, object]) -> str:
    return " ".join(str(job["if"]).split())


def test_each_release_runs_only_on_its_own_dispatch() -> None:
    path = WORKSPACE / ".github/workflows/ci.yml"
    workflow = yaml.safe_load(path.read_text())
    jobs = workflow["jobs"]
    assert "inputs.component == 'skeleton'" in _condition(jobs["release-publish"])
    assert "inputs.component == 'host-health'" in _condition(
        jobs["host-health-changes"]
    )
    # The `on` key loads as True under YAML 1.1.
    options = (workflow.get("on") or workflow[True])["workflow_dispatch"]["inputs"][
        "component"
    ]["options"]
    assert {"skeleton", "host-health"} <= set(options)


def test_release_publish_checks_and_routes_drafts_before_uploading() -> None:
    path = WORKSPACE / ".github/workflows/ci.yml"
    steps = yaml.safe_load(path.read_text())["jobs"]["release-publish"]["steps"]
    step = next(s for s in steps if s.get("name") == "Upload the draft and gate it")
    run = str(step["run"])
    check = run.find("targetCommitish")
    create = run.find('release draft "$VERSION"')
    upload = run.find("gh release upload")
    assert 0 <= check < create < upload
    assert "gh release create" not in run
    # The mismatch path fails the step before any upload.
    guard = run[check:create]
    assert "$GITHUB_SHA" in guard
    assert "exit 1" in guard


def test_host_health_release_rehearses_before_it_publishes() -> None:
    path = WORKSPACE / ".github/workflows/ci.yml"
    jobs = yaml.safe_load(path.read_text())["jobs"]
    # The gate has no concurrency group, so an unrelated push cannot replace a
    # pending release before the path check.
    gate = jobs["host-health-changes"]
    assert "concurrency" not in gate
    assert _condition(gate) == (
        "github.ref == 'refs/heads/main' && (github.event_name == 'push' ||"
        " (github.event_name == 'workflow_dispatch' &&"
        " inputs.component == 'host-health'))"
    )
    job = jobs["host-health-release"]
    assert job["needs"] == "host-health-changes"
    assert _condition(job) == "needs.host-health-changes.outputs.changed == 'true'"
    # A rehearsal queues apart from the publishes, so it cannot evict one.
    group = job["concurrency"]["group"]
    assert group.startswith("host-health-release${{")
    assert "'-rehearsal'" in group
    assert "github.event_name != 'push' && !inputs.host_health_release" in group
    steps = {s["name"]: s for s in job["steps"]}
    build = str(steps["Build the assets and check their checksums"]["run"])
    assert "//factory/host-health:release_assets" in build
    assert "sha256sum --check" in build
    for name in ("Check the tag", "Upload the draft"):
        assert steps[name]["if"] == "env.PUBLISH == 'true' && env.SKIP != 'true'"
    upload = str(steps["Upload the draft"]["run"])
    guard = upload[upload.index("targetCommitish") : upload.index("gh release upload")]
    assert "$GITHUB_SHA" in guard
    assert "exit 1" in guard
    assert '--target "$GITHUB_SHA"' in upload
    publish = steps["Tag and publish"]
    assert "env.PUBLISH == 'true'" in str(publish["if"])
    # The server tags the draft's target on publish: a pushed tag could be
    # refused after main edits a workflow, stranding the draft.
    assert "gh release edit" in str(publish["run"])
    assert "git push" not in str(publish["run"])
