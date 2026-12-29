"""Validate Markdown pull request reviews against the CUE schema."""

import json
from importlib.resources import as_file, files
from typing import TYPE_CHECKING, cast

from tbhbdev import cue_runtime
from tbhbdev.content.model import normalize
from tbhbdev.support.process import Outcome, run
lazy from tbhbdev.support.json import JSON

if TYPE_CHECKING:
    from pathlib import Path

# The file stays with the other review data.
TEMPLATE = (
    files("tbhbdev")
    .joinpath("review", "data", "PULL_REQUEST_REVIEW_TEMPLATE.md")
    .read_text(encoding="utf-8")
)

_REVIEW_SECTION_FIXES = {
    "summary": "Write one Summary paragraph of one or two sentences "
    "and at most 40 words",
    "findings": "Use up to eight Findings bullets numbered F1 onward, with a "
    "severity, kind, and up to 30 words of evidence. "
    "Include an Occurs when: clause in each P1 finding",
    "suggestions": "Use up to five Suggestions bullets numbered S1 onward, "
    "with up to 25 words each",
    "verification": "Write Verification as one to six unnumbered bullets "
    "of at most 20 words each",
}


def _review_section_order_refusal(order: list[str]) -> str:
    if "summary" not in order:
        if "verdict" in order:
            return "Rename Verdict to Summary and give the reasons for the review"
        return "Add a Summary section"
    if "verification" not in order:
        return "Add a Verification section"
    return "Use Summary, optional Findings and Suggestions, then Verification"


def _review_refusal(stderr: str, draft: JSON, *, posted: bool) -> str:
    first = stderr.strip().partition("\n")[0]
    path, _, detail = first.partition(":")
    field, _, rest = path.partition(".")
    if field == "blocks":
        section, _, constraint = rest.partition(".")
        if constraint == "source" or (
            section == "summary" and constraint == "content.0.visible"
        ):
            return f"Remove the standalone verdict line from {section.title()}"
        fix = _REVIEW_SECTION_FIXES.get(section, "Review validation failed")
        if posted and section == "findings":
            fix = (
                "Use an inline findings count, Findings bullets with severity and "
                "kind, or both with the count first"
            )
        return fix
    if field == "_err":
        return f"Findings: {detail.strip().removesuffix(':')}"
    if field == "blockOrder":
        return _review_section_order_refusal(cast("list[str]", draft["blockOrder"]))
    if field == "metadata" or first.startswith("unresolved disjunction "):
        return "Correct the schema 2 review frontmatter"
    return "Review validation failed"


def check_review(
    markdown: str,
    *,
    metadata: JSON | None = None,
    event: str = "",
    posted: bool = False,
    root: Path | None = None,
) -> list[str]:
    """Return review validation refusals, or an empty list on success.

    The pinned cue comes from the checkout at `root`, else the current directory's.
    """
    definition = "#Review"
    if metadata is None:
        definition = "#ReviewBody"
        metadata = {"event": event} if event else {}
    try:
        draft = normalize(
            markdown,
            object="pr-review",
            variant="review",
            metadata={**metadata, "posted": posted},
        )
        payload = json.dumps(draft)
    except (TypeError, ValueError) as exc:
        return [str(exc)]
    try:
        cue = cue_runtime.resolve(root)
        with as_file(files("tbhbdev").joinpath("schemas")) as schemas:
            # Fixed schema names and pinned executable. Draft JSON goes on stdin.
            done = run(
                [
                    str(cue),
                    "vet",
                    "-c",
                    "-d",
                    definition,
                    "core.cue",
                    "issue.cue",
                    "review.cue",
                    "json:",
                    "-",
                ],
                timeout=10,
                stdin=payload.encode("utf-8"),
                cwd=schemas,
            )
    except (cue_runtime.CUEError, OSError) as exc:
        return [f"Review validation could not run: {exc}"]
    if done.outcome is Outcome.TIMED_OUT:
        return ["Review validation could not run: cue timed out after 10 seconds"]
    if done.outcome is Outcome.MISSING:
        return [f"Review validation could not run: {cue} was not found"]
    if not done.ok:
        return [
            _review_refusal(
                done.stderr.decode("utf-8", errors="replace"),
                draft,
                posted=posted,
            )
        ]
    return []
