"""Attach the CI design report to a pull request review brief at launch."""

import io
import json
import subprocess  # nosec B404
import zipfile
from typing import Any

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


def _json(path: str) -> Any:  # noqa: ANN401 -- GitHub's JSON, read by key.
    return json.loads(api(path))


def _from_run(run: Any, slug: str, number: int, base: str, head: str) -> bool:  # noqa: ANN401
    """Whether RUN is a pull request run of SLUG for NUMBER with BASE and HEAD."""
    return (
        run["event"] == "pull_request"
        and run["head_sha"] == head
        and run["repository"]["full_name"].casefold() == slug.casefold()
        and any(
            item["number"] == number and item["base"]["sha"] == base
            for item in run["pull_requests"]
        )
    )


def _find(slug: str, number: int, head: str) -> str | None:
    root = f"repos/{slug}"
    base = _json(f"{root}/pulls/{number}")["base"]["sha"]
    listed = _json(f"{root}/actions/artifacts?name={ARTIFACT}&per_page=100")
    for artifact in listed["artifacts"]:
        run = artifact["workflow_run"]
        if artifact["expired"] or run["head_sha"] != head:
            continue
        if _from_run(
            _json(f"{root}/actions/runs/{run['id']}"), slug, number, base, head
        ):
            data = api(f"{root}/actions/artifacts/{artifact['id']}/zip")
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
