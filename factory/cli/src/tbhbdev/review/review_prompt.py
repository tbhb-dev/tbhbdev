"""Render a review prompt or draft skeleton from packaged text resources."""

import re
from importlib.resources import files
from string import Template
from typing import TYPE_CHECKING, cast

from tbhbdev.pull_request.frontmatter import parse_frontmatter
from tbhbdev.review import review
from tbhbdev.review.review_doc import ReviewError
from tbhbdev.review.review_policy import CHECKLIST

if TYPE_CHECKING:
    from collections.abc import Mapping

    from tbhbdev.review.review_doc import Tier, Variant

_PROMPTS = {
    (1, "a"): "tier-1.txt",
    (1, "b"): "tier-1.txt",
    (2, "a"): "tier-2-a.txt",
    (2, "b"): "tier-2-b.txt",
}
# These lens IDs are separate from the review floor's R and FE IDs.
_LENSES = ("correctness", "security", "tests-and-coverage", "docs", "scope")
_FIELDS = frozenset(
    {"run", "provider", "model", "host", "head", "repo", "pr", "base_reviewed"}
)
_TEMPLATE_FIELDS = _FIELDS | {"tier", "variant"}
_PULL_REQUEST = re.compile(r"^Judge the evidence for (\S+)#(\d+)\.", re.MULTILINE)
_NO_REPORT = re.compile(r"^No design report is available for \S+\.\n", re.MULTILINE)
_CLOSING = "After writing the draft, end your final message"
_UNFILLED = re.compile(r"\{[^{}\n]+\}|\$(?:\{|[A-Za-z_])")


def _load(name: str, *, directory: str = "review_prompt_data") -> str:
    try:
        return (
            files("tbhbdev.review")
            .joinpath(directory, name)
            .read_text(
                encoding="utf-8",  # pragma: no mutate -- Codec names ignore case.
            )
        )
    except FileNotFoundError as exc:
        message = f"Missing review prompt resource: {name}"
        raise ReviewError(message) from exc


def _common() -> tuple[str, str]:
    instructions, draft = _load("common.txt").split("\n---\n", maxsplit=1)
    return instructions, f"---\n{draft}"


def _escalation_rules() -> str:
    metadata, _ = parse_frontmatter(_load(CHECKLIST.name, directory="review_data"))
    rules = cast("dict[str, list[dict[str, str]]]", metadata)["escalate"]
    return "".join(f"- {rule['id']} {rule['reason']}\n" for rule in rules)


def _values(
    tier: Tier, variant: Variant, fields: Mapping[str, str | int], *, delta: bool
) -> dict[str, str | int]:
    if (tier, variant) not in _PROMPTS:
        message = f"Unsupported review tier or variant: {tier}, {variant}"
        raise ReviewError(message)
    if unknown := fields.keys() - _FIELDS:
        message = f"Unknown review fields: {', '.join(sorted(unknown))}"
        raise ReviewError(message)
    if delta and "base_reviewed" not in fields:
        message = "Missing review field: base_reviewed"
        raise ReviewError(message)
    return {**fields, "tier": tier, "variant": variant}


def _fill(text: str, values: Mapping[str, str | int]) -> str:
    try:
        filled = Template(text).substitute(values)
    except KeyError as exc:
        name = exc.args[0]
        issue = "Missing" if name in _TEMPLATE_FIELDS else "Unknown"
        message = f"{issue} review placeholder: {name}"
        raise ReviewError(message) from exc
    except ValueError as exc:
        message = "Invalid review placeholder syntax"
        raise ReviewError(message) from exc
    if _UNFILLED.search(filled):
        message = "Unresolved placeholder in review text"
        raise ReviewError(message)
    return filled


def render(
    tier: Tier,
    delta: bool,  # noqa: FBT001 -- Shared selection arguments for both renderers.
    variant: Variant,
    fields: Mapping[str, str | int],
    *,
    design_report: str | None = None,
) -> str:
    """Render reviewer instructions, the five lenses and the design report.

    Pass head, repo, and pr in fields. Delta reviews also require base_reviewed.
    Pass the design report built for head; None says that no report exists.
    """
    values = _values(tier, variant, fields, delta=delta)
    instructions, _ = _common()
    depth = _load(_PROMPTS[tier, variant])
    if tier == 2:  # noqa: PLR2004 -- Escalation rules apply only to tier 2.
        depth += _escalation_rules()
    scope = _load("delta.txt") if delta else ""
    lenses = "\n".join(_load(f"{lens}.txt") for lens in _LENSES)
    opening = _fill(f"{scope}{depth}\n{lenses}\n", values)
    report = report_section(str(values["head"]), design_report)
    return f"{opening}{report}\n{_fill(instructions, values)}"


def report_section(head: str, design_report: str | None) -> str:
    """The brief's design report lines for HEAD; None says no report exists."""
    if design_report is None:
        return f"No design report is available for {head}.\n"
    return f"Design report for {head}:\n{design_report}\n"


def pull_request_of(brief: str) -> int | None:
    """The pull request number a rendered review brief judges, if it names one."""
    found = _PULL_REQUEST.search(brief)
    return int(found[2]) if found else None


def attach_report(brief: str, head: str, design_report: str) -> str:
    """BRIEF with DESIGN_REPORT for HEAD where it said none was available.

    A brief with no such statement gets the report before its closing
    instructions, so the verdict line still ends it.
    """
    section = report_section(head, design_report)
    if _NO_REPORT.search(brief):
        return _NO_REPORT.sub(lambda _: section, brief, count=1)
    at = brief.find(_CLOSING)
    return f"{section}\n{brief}" if at < 0 else f"{brief[:at]}{section}\n{brief[at:]}"


def skeleton(
    tier: Tier,
    delta: bool,  # noqa: FBT001 -- Shared selection arguments for both renderers.
    variant: Variant,
    fields: Mapping[str, str | int],
) -> str:
    """Render schema 2 draft frontmatter and the unfilled review sections."""
    values = _values(tier, variant, fields, delta=delta)
    _, draft = _common()
    return _fill(draft, values) + review.TEMPLATE
