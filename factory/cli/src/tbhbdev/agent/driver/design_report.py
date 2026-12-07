"""Attach the CI design report to a pull request review brief at launch."""

import io
import json
import subprocess  # nosec B404
import zipfile
from typing import cast

from tbhbdev.agent import transport
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import Invalid
from tbhbdev.review import review_prompt
from tbhbdev.support import gh_command

ARTIFACT = "design-report"
REPORT_FILE = "design-report.md"
GITHUB = "github.com"
_TIMEOUT = 30
_REFUSALS = (
    gh_command.GHCommandError,
    OSError,
    subprocess.SubprocessError,
    Invalid,
    ValueError,
    KeyError,
    TypeError,
    zipfile.BadZipFile,
)


def api(path: str) -> bytes:
    """GET PATH from the GitHub REST API as the launching account."""
    argv = [transport.executable("gh"), "api", "--method", "GET", path]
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


def _find(slug: str, number: int, head: str) -> str | None:
    root = f"repos/{slug}"
    base = str(_at(_json(f"{root}/pulls/{number}"), "base", "sha"))
    listed = _json(f"{root}/actions/artifacts?name={ARTIFACT}&per_page=100")
    for artifact in cast("list[object]", _at(listed, "artifacts")):
        run_id = _at(artifact, "workflow_run", "id")
        if (
            _at(artifact, "expired")
            or _at(artifact, "workflow_run", "head_sha") != head
        ):
            continue
        if _from_run(_json(f"{root}/actions/runs/{run_id}"), slug, number, base, head):
            data = api(f"{root}/actions/artifacts/{_at(artifact, 'id')}/zip")
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                return archive.read(REPORT_FILE).decode("utf-8")
    return None


def with_report(prompt: str, repository: str, head: str) -> str:
    """PROMPT with the design report CI built for HEAD, when PROMPT judges a PR.

    The report must come from a live design-report artifact of a pull request
    run on the same repository, pull request, base and HEAD. Any failure to find
    it leaves the brief's missing-report statement in place.
    """
    number = review_prompt.pull_request_of(prompt)
    if number is None:
        return prompt
    try:
        git_host, owner, project = repo.parts(repository)
        report = (
            _find(f"{owner}/{project}", number, head) if git_host == GITHUB else None
        )
    except _REFUSALS:
        return prompt
    if report is None:
        return prompt
    return review_prompt.attach_report(prompt, head, report)
