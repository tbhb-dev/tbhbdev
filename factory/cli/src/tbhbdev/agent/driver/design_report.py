"""Read the CI design report for the commits in a pull request brief."""

import io
import json
import subprocess  # nosec B404
import zipfile
from typing import cast

from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import Invalid
from tbhbdev.support import gh_command

ARTIFACT = "design-report"
REPORT_FILE = "design-report.md"
GITHUB = "github.com"
_TIMEOUT = 30
_REFUSALS = (
    OSError,
    subprocess.SubprocessError,
    Invalid,
    ValueError,
    KeyError,
    TypeError,
    zipfile.BadZipFile,
)


def api(path: str) -> bytes:
    """GET PATH from the GitHub REST API as the brief producer."""
    argv = [gh_command.GH, "api", "--hostname", GITHUB, "--method", "GET", path]
    return gh_command.run(argv, stdin=b"", timeout=_TIMEOUT).stdout


def _json(path: str) -> object:
    return json.loads(api(path))


def _at(value: object, *keys: str) -> object:
    """The value under KEYS in GitHub's JSON; a different shape raises."""
    for key in keys:
        value = cast("dict[str, object]", value)[key]
    return value


def _from_run(run: object, slug: str, number: int, base: str, head: str) -> bool:
    """Whether RUN is a pull request run of SLUG for NUMBER with BASE and HEAD."""
    requests = cast("list[object]", _at(run, "pull_requests"))
    return (
        _at(run, "event") == "pull_request"
        and _at(run, "head_sha") == head
        and str(_at(run, "repository", "full_name")).casefold() == slug.casefold()
        and any(
            _at(item, "number") == number and _at(item, "base", "sha") == base
            for item in requests
        )
    )


def _find(slug: str, number: int, base: str, head: str) -> str | None:
    root = f"repos/{slug}"
    runs = _json(
        f"{root}/actions/workflows/ci.yml/runs?event=pull_request&head_sha={head}"
    )
    for run in cast("list[object]", _at(runs, "workflow_runs")):
        if _from_run(run, slug, number, base, head):
            report = _from_artifacts(root, _at(run, "id"))
            if report is not None:
                return report
    return None


def _from_artifacts(root: str, run_id: object) -> str | None:
    listed = _json(f"{root}/actions/runs/{run_id}/artifacts?name={ARTIFACT}")
    for artifact in cast("list[object]", _at(listed, "artifacts")):
        if _at(artifact, "name") == ARTIFACT and not _at(artifact, "expired"):
            data = api(f"{root}/actions/artifacts/{_at(artifact, 'id')}/zip")
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return archive.read(REPORT_FILE).decode("utf-8")
    return None


def section(repository: str, number: int, base: str, head: str) -> str:
    """Render CI's report for the pinned PR range, or a missing-report notice."""
    try:
        git_host, owner, project = repo.parts(repository)
        report = (
            _find(f"{owner}/{project}", number, base, head)
            if git_host == GITHUB
            else None
        )
    except _REFUSALS:
        report = None
    if report is None:
        return f"No design report is available for {head}.\n"
    return f"Design report for {head}:\n{report.rstrip()}\n"
