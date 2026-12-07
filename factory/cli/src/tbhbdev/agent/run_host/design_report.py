"""Attach the matching CI design-report artifact to a review run brief."""

import io
import re
import zipfile
from typing import TYPE_CHECKING, cast

import httpx2

from tbhbdev.agent import credentials
from tbhbdev.agent.decisions import repo
from tbhbdev.agent.model import Invalid
from tbhbdev.support import design_report as design_report_format
from tbhbdev.support import github_rest, github_tls

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run

_ARTIFACT_NAME = "design-report"
_REPORT_FILE = "design-report.md"
_WORKFLOW_PATH = ".github/workflows/ci.yml"
_MAX_REPORT_BYTES = 1024 * 1024
_PR_PATTERNS = (
    re.compile(r"^# Review [^\s#]+#([1-9][0-9]*)\b", re.MULTILINE),
    re.compile(r"\bReview pull request ([1-9][0-9]*)\b"),
    re.compile(r"\btbhbdev review draft ([1-9][0-9]*)\b"),
)
_FETCH_ERRORS = (
    OSError,
    ValueError,
    KeyError,
    TypeError,
    Invalid,
    httpx2.HTTPError,
    zipfile.BadZipFile,
)


def section(run: Run, text: str) -> str:
    """Return the rendered design-report section for a review run."""
    head = run.request.commit or "unknown"
    report = fetch(run, text) if run.request.commit else None
    return design_report_format.format_section(report, head)


def fetch(run: Run, text: str) -> str | None:
    """Fetch the matching design-report.md for a review run, or None if unavailable."""
    head = run.request.commit
    if not head:
        return None
    try:
        host, owner, repository = repo.parts(run.request.repo)
        token = (
            credentials.fetch_token(run.request, run.settings)
            if host == "github.com"
            else None
        )
        if not token:
            return None
        with github_rest.client(github_rest.READ, token) as http:
            return _fetch_with_client(http, f"{owner}/{repository}", run, text, head)
    except _FETCH_ERRORS:
        return None


def _fetch_with_client(
    http: httpx2.Client, slug: str, run: Run, text: str, head: str
) -> str | None:
    resolved = _resolve_pr(http, slug, run, text, head)
    if resolved is None:
        return None
    pr_number, base_sha = resolved
    artifact_id = _find_artifact_id(http, slug, pr_number, base_sha, head)
    if artifact_id is None:
        return None
    return _download_report(http, slug, artifact_id)


def _context_pr_number(run: Run, text: str) -> int | None:
    attributes = dict(run.request.attributes)
    for key in ("tbhb.brief.pr", "tbhb.run.pr"):
        if (number := _positive_int(attributes.get(key))) is not None:
            return number
    pr_path = run.files.path("pr")
    if (
        pr_path.is_file()
        and (number := _positive_int(pr_path.read_text(encoding="utf-8"))) is not None
    ):
        return number
    for pattern in _PR_PATTERNS:
        if match := pattern.search(text):
            return int(match.group(1))
    return None


def _positive_int(value: str | None) -> int | None:
    if value is None:
        return None
    stripped = value.strip()
    if stripped.isdigit() and (number := int(stripped)) > 0:
        return number
    return None


def _resolve_pr(
    http: httpx2.Client,
    slug: str,
    run: Run,
    text: str,
    head: str,
) -> tuple[int, str] | None:
    if (pr_number := _context_pr_number(run, text)) is not None:
        response = http.get(f"/repos/{slug}/pulls/{pr_number}")
        response.raise_for_status()
        return _pr_identity(response.json(), expected_number=pr_number)

    pulls = github_rest.paginate(http, f"/repos/{slug}/commits/{head}/pulls")
    open_prs = [
        pr for pr in pulls if isinstance(pr, dict) and pr.get("state") == "open"
    ]
    if len(open_prs) == 1:
        return _pr_identity(open_prs[0])
    if len(open_prs) > 1:
        at_head = [
            pr
            for pr in open_prs
            if isinstance(pr_head := pr.get("head"), dict)
            and pr_head.get("sha") == head
        ]
        if len(at_head) == 1:
            return _pr_identity(at_head[0])
    return None


def _pr_identity(
    record: object, *, expected_number: int | None = None
) -> tuple[int, str] | None:
    if not isinstance(record, dict):
        return None
    number = record.get("number")
    if not isinstance(number, int) or isinstance(number, bool) or number <= 0:
        return None
    if expected_number is not None and number != expected_number:
        return None
    base = record.get("base")
    base_sha = base.get("sha") if isinstance(base, dict) else None
    if not isinstance(base_sha, str) or not base_sha:
        return None
    return number, base_sha


def _find_artifact_id(
    http: httpx2.Client,
    slug: str,
    pr_number: int,
    base_sha: str,
    head_sha: str,
) -> int | None:
    response = http.get(
        f"/repos/{slug}/actions/workflows/ci.yml/runs",
        params={"head_sha": head_sha, "event": "pull_request", "per_page": 100},
    )
    response.raise_for_status()
    payload: object = response.json()
    runs: object = payload.get("workflow_runs") if isinstance(payload, dict) else None
    if not isinstance(runs, list):
        return None
    for wr in cast("list[object]", runs):
        if not isinstance(wr, dict) or not _matches_run(
            wr, pr_number, base_sha, head_sha
        ):
            continue
        run_id: object = wr.get("id")
        if not isinstance(run_id, int) or isinstance(run_id, bool):
            continue
        if (artifact_id := _run_artifact_id(http, slug, run_id)) is not None:
            return artifact_id
    return None


def _run_artifact_id(http: httpx2.Client, slug: str, run_id: int) -> int | None:
    art_resp = http.get(
        f"/repos/{slug}/actions/runs/{run_id}/artifacts",
        params={"name": _ARTIFACT_NAME, "per_page": 100},
    )
    art_resp.raise_for_status()
    art_payload: object = art_resp.json()
    artifacts: object = (
        art_payload.get("artifacts") if isinstance(art_payload, dict) else None
    )
    if not isinstance(artifacts, list):
        return None
    for artifact in cast("list[object]", artifacts):
        if (
            isinstance(artifact, dict)
            and artifact.get("name") == _ARTIFACT_NAME
            and artifact.get("expired") is False
            and isinstance(artifact_id := artifact.get("id"), int)
            and not isinstance(artifact_id, bool)
        ):
            return artifact_id
    return None


def _matches_run(wr: object, pr_number: int, base_sha: str, head_sha: str) -> bool:
    if not isinstance(wr, dict):
        return False
    if wr.get("event") != "pull_request" or wr.get("head_sha") != head_sha:
        return False
    if (path := wr.get("path")) is not None and path != _WORKFLOW_PATH:
        return False
    pull_requests: object = wr.get("pull_requests")
    if not isinstance(pull_requests, list):
        return False
    return any(
        isinstance(entry, dict)
        and entry.get("number") == pr_number
        and isinstance(base := entry.get("base"), dict)
        and base.get("sha") == base_sha
        and isinstance(head := entry.get("head"), dict)
        and head.get("sha") == head_sha
        for entry in cast("list[object]", pull_requests)
    )


def _download_report(http: httpx2.Client, slug: str, artifact_id: int) -> str | None:
    response = http.get(f"/repos/{slug}/actions/artifacts/{artifact_id}/zip")
    if response.is_redirect and (location := response.headers.get("location")):
        download = httpx2.get(
            location,
            timeout=20,
            follow_redirects=False,
            trust_env=False,
            verify=github_tls.public_roots(),
        )
        download.raise_for_status()
        archive_bytes = download.content
    else:
        response.raise_for_status()
        archive_bytes = response.content

    with zipfile.ZipFile(io.BytesIO(archive_bytes)) as archive:
        if _REPORT_FILE not in archive.namelist():
            return None
        info = archive.getinfo(_REPORT_FILE)
        if info.file_size > _MAX_REPORT_BYTES:
            return None
        content = archive.read(_REPORT_FILE).decode("utf-8")
    return content if content.strip() else None
