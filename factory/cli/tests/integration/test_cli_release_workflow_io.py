# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise the CLI release steps of the CI workflow."""

import hashlib
import json
import os
import subprocess
from pathlib import Path
from typing import cast

import pytest
import yaml

WORKFLOW = next(
    parent.parent / ".github/workflows/ci.yml"
    for parent in Path(__file__).resolve().parents
    if parent.name == "factory"
)
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@example.com"]


def _job(name: str) -> dict[str, object]:
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"][name]
    assert isinstance(job, dict)
    return job


def _run_release_step(
    job: str, name: str, commands: str, cwd: Path, **env: str
) -> subprocess.CompletedProcess[str]:
    steps = cast("list[dict[str, object]]", _job(job)["steps"])
    script = next(step["run"] for step in steps if step["name"] == name)
    assert isinstance(script, str)
    return subprocess.run(
        ["bash", "-eo", "pipefail", "-c", commands + script],
        cwd=cwd,
        env={**os.environ, **env},
        check=False,
        capture_output=True,
        text=True,
    )


def test_cli_release_requires_reviewed_main() -> None:
    publish = _job("publish-cli")
    assert publish["environment"] == "cli-release"
    assert "github.ref == 'refs/heads/main'" in str(publish["if"])
    assert publish["needs"] == ["conclusion", "release-assets"]


@pytest.mark.parametrize(
    ("case", "success", "publishes"),
    [
        ("new", True, False),
        ("retry", True, True),
        ("published", True, False),
        ("wrong-tag", False, False),
        ("wrong-target", False, False),
        ("missing-asset", False, False),
        ("wrong-digest", False, False),
    ],
)
def test_cli_release_draft(
    tmp_path: Path, case: str, success: bool, publishes: bool
) -> None:
    commit = "a" * 40
    tag = "factory/cli/v0.1.0"
    assets = tmp_path / "release"
    assets.mkdir()
    names = [
        f"tbhbdev-next_{system}_{cpu}"
        for system in ("darwin", "linux")
        for cpu in ("amd64", "arm64")
    ]
    digest = hashlib.sha256(b"skeleton").hexdigest()
    manifest = "".join(f"{digest}  {name}\n" for name in names)
    (assets / "SHA256SUMS").write_text(manifest)
    for name in names:
        (assets / name).write_bytes(b"skeleton")
    rows = [
        {"name": name, "state": "uploaded", "digest": f"sha256:{digest}"}
        for name in names
    ]
    rows.append(
        {
            "name": "SHA256SUMS",
            "state": "uploaded",
            "digest": f"sha256:{hashlib.sha256(manifest.encode()).hexdigest()}",
        }
    )
    if case == "missing-asset":
        rows.pop()
    if case == "wrong-digest":
        rows[0]["digest"] = f"sha256:{'0' * 64}"
    release = {
        "id": 42,
        "tag_name": tag,
        "target_commitish": "b" * 40 if case == "wrong-target" else commit,
        "draft": case != "published",
        "immutable": case == "published",
        "assets": rows,
    }
    (tmp_path / "release.json").write_text(json.dumps(release))
    fake = r"""
git() {
  case "$1" in
    show-ref) [[ $CASE != new ]] ;;
    rev-parse)
      if [[ $CASE == wrong-tag ]]; then printf '%040d\n' 0; else echo "$COMMIT"; fi ;;
    cat-file) echo tag ;;
    -c | push) echo "$*" >> calls ;;
    *) return 1 ;;
  esac
}
gh() {
  case "$*" in
    'auth setup-git') ;;
    'api -X POST repos/project/repository/releases '*)
      echo created >> calls
      echo 42 ;;
    'release upload '*) echo uploaded >> calls ;;
    'api --paginate --slurp repos/project/repository/releases')
      if [[ $CASE == new ]]; then echo '[[]]'; else jq -s '[.]' release.json; fi ;;
    'api repos/project/repository/releases/42') cat release.json ;;
    'api -X PATCH repos/project/repository/releases/42 -F draft=false')
      echo published >> calls
      echo '{"immutable":true}' ;;
    *) return 1 ;;
  esac
}
"""
    result = _run_release_step(
        "publish-cli",
        "Stage or publish the release",
        fake,
        tmp_path,
        CASE=case,
        COMMIT=commit,
        VERSION="0.1.0",
        GITHUB_REPOSITORY="project/repository",
        PUBLISH="false" if case == "new" else "true",
    )
    assert (result.returncode == 0) is success, result.stderr
    calls = tmp_path / "calls"
    operations = calls.read_text().splitlines() if calls.exists() else []
    assert ("published" in operations) is publishes
    assert ("created" in operations) is (case == "new")
    assert ("uploaded" in operations) is (case == "new")


@pytest.mark.parametrize(
    ("pin", "changed", "fresh"),
    [("v0.1.9", False, False), ("v0.1.10", False, True), ("v0.1.10", True, False)],
)
def test_cli_release_pins(tmp_path: Path, pin: str, changed: bool, fresh: bool) -> None:
    fake = r"""
bazelisk() {
  jq -n --arg pin "$PIN" \
    '{Require: [{Path: "go.tbhb.dev/tbhbdev/factory/x", Version: $pin}]}'
}
"""
    subprocess.run([*GIT, "init", "-q"], cwd=tmp_path, check=True)
    cli = tmp_path / "factory/cli"
    cli.mkdir(parents=True)
    (cli / "go.sum").write_text(f"go.tbhb.dev/tbhbdev/factory/x {pin} h1:sum\n")
    source = cli.parent / "x/x.go"
    source.parent.mkdir()
    source.write_text("package x\n")
    subprocess.run([*GIT, "add", "."], cwd=tmp_path, check=True)
    subprocess.run([*GIT, "commit", "-qm", "initial"], cwd=tmp_path, check=True)
    for version in ("v0.1.9", "v0.1.10"):
        subprocess.run(
            [*GIT, "tag", "-am", version, f"factory/x/{version}"],
            cwd=tmp_path,
            check=True,
        )
    if changed:
        source.write_text("package x\n\nconst New = true\n")
        subprocess.run([*GIT, "commit", "-qam", "change"], cwd=tmp_path, check=True)
    result = _run_release_step(
        "release-assets", "Verify fresh CLI module pins", fake, tmp_path, PIN=pin
    )
    assert (result.returncode == 0) is fresh, result.stderr
