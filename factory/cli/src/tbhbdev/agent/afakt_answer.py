"""Post the review in the answer of a run's own launch in afakt."""

import json
import re
from pathlib import Path
from typing import TYPE_CHECKING

from tbhbdev.agent import review_post, runfiles
from tbhbdev.agent.afakt_client import LAUNCH_ID
from tbhbdev.support.json import as_dict

if TYPE_CHECKING:
    from tbhbdev.agent.run_host.state import Prepared, Run

OPENING = "<review-draft>"
CLOSING = "</review-draft>"
VERDICT = re.compile(r"VERDICT: (GO|BLOCK|NO-GO) ([0-9a-f]+)")
NUMBER = re.compile(r"[1-9][0-9]*")
RECORD_LIMIT = 1024 * 1024


def split(answer: str, head: str) -> tuple[str, str]:
    """The draft and the verdict of ANSWER, which has to judge HEAD.

    Raises:
        PostRefusedError: The answer is empty or has another form.
    """
    if not answer.strip():
        message = "the answer of the launch is empty"
        raise review_post.PostRefusedError(message)
    lines = answer.split("\n")
    if (lines.count(OPENING), lines.count(CLOSING)) != (1, 1):
        message = f"the answer needs exactly one {OPENING} block"
        raise review_post.PostRefusedError(message)
    start, end = lines.index(OPENING), lines.index(CLOSING)
    draft = "".join(f"{line}\n" for line in lines[start + 1 : end])
    if len(draft.encode()) > review_post.DRAFT_LIMIT:
        message = f"the draft exceeds {review_post.DRAFT_LIMIT // 1024} KiB"
        raise review_post.PostRefusedError(message)
    # A block that closes before it opens leaves its opening line in the rest.
    verdict = VERDICT.fullmatch("\n".join(lines[end + 1 :]).strip("\n"))
    if verdict is None or verdict[2] != head:
        message = "the answer has to end with one verdict line for the pinned head"
        raise review_post.PostRefusedError(message)
    return draft, verdict[1]


def check_provider(run: Run, clone: Path, merge_base: str, head: str) -> None:
    """Refuse a review by a provider that wrote part of the change."""
    provider = review_post.provider_of(run.request.harness, run.request.model)
    if provider is None:
        message = "the provider of the run's model is unknown"
        raise review_post.PostRefusedError(message)
    if provider in review_post.makers(clone, merge_base, head):
        message = f"{provider} wrote part of the change"
        raise review_post.PostRefusedError(message)


def launch_id(run: Run) -> str:
    """The launch that the client recorded for this run."""
    path = run.files.path("afakt.json")
    record = as_dict(json.loads(runfiles.read_owned(path, RECORD_LIMIT, "launch")))
    found = (record or {}).get("launch_id")
    if not isinstance(found, str) or not LAUNCH_ID.fullmatch(found):
        message = "the record of the launch has no valid ID"
        raise review_post.PostRefusedError(message)
    return found


def read(run: Run, clone: Path) -> review_post.Submission:
    """The review in the answer of the run's launch, with the launch in its trailer.

    Raises:
        PostRefusedError: Part of it is missing, malformed or for another change.
    """
    head = run.request.commit or ""
    attributes = dict(run.request.attributes)
    number = attributes.get("tbhb.brief.pr", "")
    merge_base = attributes.get("tbhb.run.merge_base")
    if not NUMBER.fullmatch(number) or not merge_base:
        message = "the request names no pull request or no merge base"
        raise review_post.PostRefusedError(message)
    try:
        path = run.files.path("out")
        answer = runfiles.read_owned(path, review_post.OUTPUT_LIMIT, "answer")
        draft, verdict = split(answer, head)
        check_provider(run, clone, merge_base, head)
        signed = review_post.trailer(run, "", review_post.harness_slug(run))
        # Commits never name a launch, so their grammar doesn't know it.
        signed = f"{signed};launch={launch_id(run)}"
    except review_post.PostRefusedError:
        raise
    except (OSError, ValueError) as exc:
        raise review_post.PostRefusedError(str(exc)) from None
    return review_post.Submission(
        run.request.repo,
        int(number),
        draft,
        head,
        signed,
        clone,
        verdict,
        merge_base=merge_base,
    )


def posted(run: Run, prepared: Prepared) -> bool:
    """Ensure the review of the run's launch is posted and recorded."""
    clone = Path(prepared.paths.worktree)
    return review_post.post(run, lambda: read(run, clone))
