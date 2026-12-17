import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import cast

import pytest

from tbhbdev import cue_runtime
from tbhbdev.content.model import normalize
from tbhbdev.pull_request.frontmatter import parse_frontmatter

CLI = Path(__file__).resolve().parents[2]
PM = CLI / "src/tbhbdev/pm"
SM_TESTDATA = CLI / "src/tbhbdev/sm/schemas/testdata"


def test_comment_retry_posts_once_from_an_installed_build(tmp_path: Path) -> None:
    source = Path(__file__).absolute().parents[2]
    package = tmp_path / "venv/lib/python3.15/site-packages/tbhbdev"
    shutil.copytree(
        source / "src/tbhbdev",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "BUILD.bazel"),
        ignore_dangling_symlinks=True,
    )

    script = r"""
from unittest.mock import patch

from tbhbdev import cli
from tbhbdev.support.gh_command import GHCommandError

with (
    patch("tbhbdev.content.issues.GitHubClient") as github,
    patch("tbhbdev.content.issues._scan"),
    patch("tbhbdev.content.issue_client.vale_errors", return_value=[]),
):
    client = github.return_value
    client.graphql.return_value = {"data": {"viewer": {"login": "reviewer"}}}
    repo = {"full_name": "example/demo", "visibility": "public"}
    client.rest.side_effect = [
        repo,
        GHCommandError(1, ["gh", "api"], "", "gh: connection failed\n"),
        repo,
        {"id": 42},
    ]
    note = "Checked the `schema` in this build."
    args = ["issue", "comment", "example/demo#7", "--body", note]
    assert cli.main([*args, "--request-id", "failed-comment"]) == 2
    assert cli.main(args) == 0
    posts = [call.args for call in client.rest.call_args_list if call.args[0] == "POST"]
    assert len(posts) == 2
    for _, path, payload in posts:
        assert path == "/repos/example/demo/issues/7/comments"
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
    assert "gh failed (exit 1) (request ID failed-comment)" in done.stderr
    assert "gh: connection failed\n" in done.stderr
    result = json.loads(done.stdout)
    assert result["id"] == 42
    assert result["receipt"]["completed_steps"] == ["add_comment"]


def test_create_change_dry_run_from_an_installed_build(tmp_path: Path) -> None:
    source = Path(__file__).absolute().parents[2]
    package = tmp_path / "venv/lib/python3.15/site-packages/tbhbdev"
    shutil.copytree(
        source / "src/tbhbdev",
        package,
        ignore=shutil.ignore_patterns("__pycache__", "BUILD.bazel"),
        ignore_dangling_symlinks=True,
    )

    script = r"""
import contextlib
import io
import json
import sys
from pathlib import Path
from unittest.mock import patch

from tbhbdev import cli

sections = {
    "change": "## Change\n\nInstall the new certificate and reload the proxy service.",
    "rollback": "## Rollback\n\nRestore the previous certificate and reload the proxy.",
    "approver": "## Approver\n\nThe operations lead approved this rotation.",
}
prose = "\n\n".join(sections.values()) + "\n"
body = Path("change-body.md")
body.write_text(prose, encoding="utf-8")

with (
    patch("tbhbdev.pull_request.issue_creation.GitHubClient") as github,
    patch("tbhbdev.content.issues._scan"),
    patch("tbhbdev.content.issue_client.vale_errors", return_value=[]),
    patch("tbhbdev.pull_request.close.trailer"),
):
    client = github.return_value
    client.rest.return_value = {
        "full_name": "example/work-private",
        "visibility": "private",
    }
    base_args = [
        "issue",
        "create",
        "--repo",
        "example/work-private",
        "--type",
        "Change",
        "--title",
        "Rotate edge certificate on proxy",
        "--body-file",
        str(body),
        "--dry-run",
    ]
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        status = cli.main(base_args)
    assert status == 0, status
    payload = json.loads(stdout.getvalue())
    assert payload["type"] == "Change"
    assert payload["body"] == prose
    assert [c.args[:2] for c in client.rest.call_args_list] == [
        ("GET", "/repos/example/work-private")
    ]

    for missing in sections:
        partial = "\n\n".join(
            text for key, text in sections.items() if key != missing
        )
        body.write_text(f"{partial}\n", encoding="utf-8")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            status = cli.main(base_args)
        assert status == 1, (missing, status, stderr.getvalue())
        assert f"blocks.{missing}" in stderr.getvalue(), (missing, stderr.getvalue())

    body.write_text("", encoding="utf-8")
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        status = cli.main(base_args)
    assert status == 1, (status, stderr.getvalue())
    for key in sections:
        assert f"blocks.{key}" in stderr.getvalue(), (key, stderr.getvalue())
"""
    env = os.environ | {
        "HOME": str(tmp_path),
        "PYTHONPATH": os.pathsep.join(
            [str(package.parent), os.environ.get("PYTHONPATH", "")]
        ),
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


def lint_stdin(text: str, kind: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            "-c",
            "from tbhbdev import cli; raise SystemExit(cli.main())",
            "issue",
            "lint",
            "-",
            "--type",
            kind,
        ],
        input=text,
        capture_output=True,
        text=True,
        check=False,
    )


@pytest.mark.parametrize(
    ("kind", "fixture", "expected"),
    [
        ("change", "irreversible.valid", None),
        (
            "change",
            "irreversible-rollback.invalid",
            "[rollback] Omit the Rollback section",
        ),
        ("change", "missing-rollback.invalid", "[rollback] field is required"),
        ("problem", "recurring.valid", None),
        ("problem", "recurrence-missing.invalid", "[recurrence] field is required"),
        ("problem", "recurrence.invalid", '"Often"'),
        ("decision", "options.valid", None),
        ("decision", "options-six.valid", None),
        ("decision", "rendered.valid", None),
        ("decision", "authority-missing.invalid", "[metadata]"),
        ("decision", "options-one.invalid", "[options]"),
    ],
)
def test_issue_lint_reads_stdin(kind: str, fixture: str, expected: str | None) -> None:
    text = (PM / "schemas/testdata" / kind / f"{fixture}.md").read_text(
        encoding="utf-8"
    )
    done = lint_stdin(text, kind)
    assert done.returncode == int(expected is not None), done.stderr
    assert (expected or "0 errors, 0 warnings.") in done.stdout


def test_issue_lint_rejects_an_invalid_problem_severity() -> None:
    text = (PM / "schemas/testdata/problem/recurring.valid.md").read_text(
        encoding="utf-8"
    )
    done = lint_stdin(text.replace("severity: SEV3", "severity: SEV9"), "problem")
    assert done.returncode == 1, done.stderr
    assert 'error cue [metadata] conflicting values "SEV3" and "SEV9"' in done.stdout


@pytest.mark.parametrize(
    ("kind", "variant", "definition"),
    [
        ("issue", "request", "#TypedIssue & #Variant"),
        ("issue-comment", "transition", "#Variant"),
        ("issue-comment", "work-note", "#Variant"),
    ],
)
@pytest.mark.parametrize(("outcome", "expected"), [("valid", 0), ("invalid", 1)])
def test_service_schema_fixtures(
    kind: str, variant: str, definition: str, outcome: str, expected: int
) -> None:
    paths = sorted((SM_TESTDATA / variant).glob(f"*.{outcome}.*"))
    assert paths, f"Missing {outcome} {variant} fixtures"

    schemas = ("core.cue", "taxonomy.cue", f"{kind}.{variant}.cue")
    command = [str(cue_runtime.resolve()), "vet", "-c", "-d", definition]
    command.extend(str(CLI / "schemas" / name) for name in schemas)
    command.extend(("json:", "-"))
    for path in paths:
        metadata, body = parse_frontmatter(path.read_text(encoding="utf-8"))
        draft = normalize(
            body.lstrip("\n"),
            object=kind,
            variant=variant,
            metadata=cast("dict[str, object]", metadata or {}),
        )
        result = subprocess.run(
            command,
            input=json.dumps(draft),
            capture_output=True,
            encoding="utf-8",
            check=False,
        )
        assert result.returncode == expected, f"{path}: {result.stderr}"


@pytest.mark.parametrize(
    ("reversibility", "rollback_section"),
    [
        ("Reversible", "## Rollback\n\nRestore the previous proxy certificate."),
        ("Irreversible", ""),
    ],
)
def test_filled_change_template(reversibility: str, rollback_section: str) -> None:
    text = (PM / "templates/change.md.tmpl").read_text(encoding="utf-8")
    values = {
        "area": "area:factory",
        "authority": "Policy",
        "reversibility": reversibility,
        "title": "Rotate the edge certificate on the proxy",
        "change": "Install the new certificate and reload the proxy service.",
        "rollback_section": rollback_section,
        "approver": "The operations lead approved this rotation.",
    }
    for key, value in values.items():
        text = text.replace("{{" + key + "}}", value)
    assert "{{" not in text
    done = lint_stdin(text, "change")
    assert done.returncode == 0, done.stdout + done.stderr
