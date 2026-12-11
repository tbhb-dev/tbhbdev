import json
import os
import shutil
import subprocess
import sys
from pathlib import Path


def test_comment_posts_from_an_installed_build(tmp_path: Path) -> None:
    source = Path(__file__).absolute().parents[2]
    package = tmp_path / "venv/lib/python3.15/site-packages/tbhbdev"
    shutil.copytree(
        source / "src/tbhbdev",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "BUILD.bazel"),
        ignore_dangling_symlinks=True,
    )
    # The schema folder sits beside the source root, as in the checkout.
    shutil.copytree(
        source / "schemas",
        package.parents[1] / "schemas",
        ignore=shutil.ignore_patterns("testdata"),
    )

    script = r"""
from unittest.mock import patch

from tbhbdev import cli

with (
    patch("tbhbdev.content.issues.GitHubClient") as github,
    patch("tbhbdev.content.issues._scan"),
    patch("tbhbdev.content.issue_client.vale_errors", return_value=[]),
):
    client = github.return_value
    client.graphql.return_value = {"data": {"viewer": {"login": "reviewer"}}}
    client.rest.side_effect = [
        {"full_name": "example/demo", "visibility": "public"},
        {"id": 42},
    ]
    note = "Checked the `schema` in this build."
    status = cli.main(["issue", "comment", "example/demo#7", "--body", note])
    if status:
        raise SystemExit(status)
    method, path, payload = client.rest.call_args.args
    assert (method, path) == ("POST", "/repos/example/demo/issues/7/comments")
    assert f"\n\n{note}\n\n<!-- tbhbdev-note:" in payload["body"]
"""
    env = os.environ | {
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join(
            [str(package.parent), os.environ.get("PYTHONPATH", "")]
        ),
        "TBHBDEV_AUDIT_LOG": str(tmp_path / "audit.jsonl"),
        "TBHBDEV_ISSUE_JOURNAL": str(tmp_path / "journal"),
        "TBHBDEV_ISSUE_WRITER": "github",
        "XDG_CONFIG_HOME": str(tmp_path),
        "XDG_DATA_HOME": str(tmp_path),
    }
    done = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == {"id": 42}
