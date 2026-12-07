"""Render a review prompt or draft skeleton from packaged text resources."""

import re
from importlib.resources import files
from string import Template
from typing import TYPE_CHECKING, TypedDict, Unpack, cast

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


def _design_report(report: str | None, head: str | int) -> str:
    body = report.strip() if report is not None else ""
    if body:
        return f"### Design report\n{body}"
    return f"### Design report\nMissing: no matching design-report artifact for {head}."


class _RenderOptions(TypedDict, total=False):
    go: bool
    design_report: str | None


def render(
    tier: Tier,
    delta: bool,  # noqa: FBT001 -- Shared selection arguments for both renderers.
    variant: Variant,
    fields: Mapping[str, str | int],
    **options: Unpack[_RenderOptions],
) -> str:
    """Render reviewer instructions and the five lenses.

    Pass head, repo, and pr in fields. Delta reviews also require base_reviewed.
    Set go=True to include the opt-in Go review section.
    Pass design_report to attach the matching design-report diff, or None when missing.
    """
    go = options.get("go", False)
    design_report = options.get("design_report")
    values = _values(tier, variant, fields, delta=delta)
    instructions, _ = _common()
    depth = _load(_PROMPTS[tier, variant])
    if tier == 2:  # noqa: PLR2004 -- Escalation rules apply only to tier 2.
        depth += _escalation_rules()
    scope = _load("delta.txt") if delta else ""
    lenses = "\n".join(_load(f"{lens}.txt") for lens in _LENSES)
    extra = f"\n{_load('go.txt')}" if go else ""
    lead = _fill(f"{scope}{depth}\n{lenses}{extra}", values)
    report = _design_report(design_report, values["head"])
    tail = _fill(instructions, values)
    return f"{lead}\n{report}\n{tail}"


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
