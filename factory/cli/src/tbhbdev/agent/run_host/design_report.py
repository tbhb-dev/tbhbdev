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
from tbhbdev.support.github import rest as github_rest
from tbhbdev.support.github import tls as github_tls
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Run

_ARTIFACT_NAME = "design-report"
_REPORT_FILE = "design-report.md"
_MAX_REPORT_BYTES = 1024 * 1024
_PR_PATTERNS = (
    re.compile(r"^# Review [^\s#]+#([1-9][0-9]*)\b", re.MULTILINE),
    re.compile(r"\bReview pull request ([1-9][0-9]*)\b"),
    re.compile(r"\btbhbdev review draft ([1-9][0-9]*)\b"),
)


def section(run: Run, text: str) -> str:
    """Return the rendered design-report section for a review run."""
    head = run.request.commit or "unknown"
    return design_report_format.format_section(fetch(run, text), head)


def fetch(run: Run, text: str) -> str | None:
    """Fetch the matching design-report.md for a review run, or None if unavailable."""
    head = run.request.commit
    if not head:
        return None
    try:
        host, owner, repository = repo.parts(run.request.repo)
        if host != "github.com" or not (
            token := credentials.fetch_token(run.request, run.settings)
        ):
            return None
        with github_rest.client(github_rest.READ, token) as http:
            slug = f"{owner}/{repository}"
            if (resolved := _resolve_pr(http, slug, run, text, head)) is None:
                return None
            if (artifact_id := _find_artifact_id(http, slug, resolved, head)) is None:
                return None
            return _download_report(http, slug, artifact_id)
    except (
        AttributeError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        Invalid,
        httpx2.HTTPError,
        zipfile.BadZipFile,
    ):
        return None


def _context_pr_number(run: Run, text: str) -> int | None:
    raw = [
        dict(run.request.attributes).get(k) for k in ("tbhb.brief.pr", "tbhb.run.pr")
    ]
    if (pr_path := run.files.path("pr")).is_file():
        raw.append(pr_path.read_text(encoding="utf-8"))
    for value in raw:
        if value and (s := value.strip()).isdigit() and int(s) > 0:
            return int(s)
    for pattern in _PR_PATTERNS:
        if match := pattern.search(text):
            return int(match.group(1))
    return None


def _resolve_pr(
    http: httpx2.Client, slug: str, run: Run, text: str, head: str
) -> tuple[int, str] | None:
    if (pr_number := _context_pr_number(run, text)) is not None:
        response = http.get(f"/repos/{slug}/pulls/{pr_number}")
        response.raise_for_status()
        return _pr_identity(response.json())

    pulls = github_rest.paginate(http, f"/repos/{slug}/commits/{head}/pulls")
    open_prs = [
        pr for pr in pulls if isinstance(pr, dict) and pr.get("state") == "open"
    ]
    if len(open_prs) > 1:
        open_prs = [
            pr
            for pr in open_prs
            if isinstance(pr_head := pr.get("head"), dict)
            and pr_head.get("sha") == head
        ]
    return _pr_identity(open_prs[0]) if len(open_prs) == 1 else None


def _pr_identity(record: JSON) -> tuple[int, str] | None:
    number, base = record.get("number"), record.get("base")
    sha = base.get("sha") if isinstance(base, dict) else None
    ok = isinstance(number, int) and not isinstance(number, bool) and number > 0
    return (number, sha) if ok and isinstance(sha, str) and sha else None


def _find_artifact_id(
    http: httpx2.Client, slug: str, pr: tuple[int, str], head_sha: str
) -> int | None:
    response = http.get(
        f"/repos/{slug}/actions/workflows/ci.yml/runs",
        params={"head_sha": head_sha, "event": "pull_request", "per_page": 100},
    )
    response.raise_for_status()
    for wr in response.json().get("workflow_runs") or ():
        if (
            isinstance(wr, dict)
            and _matches_run(wr, pr, head_sha)
            and isinstance(run_id := wr.get("id"), int)
        ):
            art_resp = http.get(
                f"/repos/{slug}/actions/runs/{run_id}/artifacts",
                params={"name": _ARTIFACT_NAME, "per_page": 100},
            )
            art_resp.raise_for_status()
            for artifact in art_resp.json().get("artifacts") or ():
                if (
                    artifact.get("name") == _ARTIFACT_NAME
                    and artifact.get("expired") is False
                    and isinstance(artifact_id := artifact.get("id"), int)
                ):
                    return artifact_id
    return None


def _matches_run(wr: JSON, pr: tuple[int, str], head_sha: str) -> bool:
    pr_number, base_sha = pr
    pull_requests = wr.get("pull_requests")
    if (
        wr.get("event") != "pull_request"
        or wr.get("head_sha") != head_sha
        or wr.get("path") not in (None, ".github/workflows/ci.yml")
        or not isinstance(pull_requests, list)
    ):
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
        response = httpx2.get(
            location,
            timeout=20,
            follow_redirects=False,
            trust_env=False,
            verify=github_tls.public_roots(),
        )
    response.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        if (
            _REPORT_FILE not in archive.namelist()
            or archive.getinfo(_REPORT_FILE).file_size > _MAX_REPORT_BYTES
        ):
            return None
        content = archive.read(_REPORT_FILE).decode("utf-8")
    return content if content.strip() else None
