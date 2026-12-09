"""Check packaged review prompts and their schema 2 draft skeletons."""

import re
import zipfile
from importlib.resources import files
from typing import TYPE_CHECKING, cast

import pytest
from cue_fixtures import review_cue as review_cue  # noqa: PLC0414

from tbhbdev import content_review
from tbhbdev.review import doc as review_doc
from tbhbdev.review import prompt as review_prompt
from tbhbdev.review.doc import ReviewError

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture

    from tbhbdev.review.doc import Tier, Variant

HEAD = "192837465a" * 4
BASE_REVIEWED = "b52a076891" * 4
FIELDS: dict[str, str | int] = {
    "run": "review-storage",
    "provider": "openai",
    "model": "gpt-6",
    "host": "reviewer.example.org",
    "head": HEAD,
    "repo": "tbhb-dev/tbhbdev",
    "pr": 385,
}
LENSES = {
    "correctness": "C",
    "security": "S",
    "tests-and-coverage": "T",
    "docs": "D",
    "scope": "P",
}


def _resource(name: str) -> str:
    return (
        files("tbhbdev.review")
        .joinpath("review_prompt_data", f"{name}.txt")
        .read_text(encoding="utf-8")
    )


@pytest.mark.usefixtures("review_cue")
@pytest.mark.parametrize(
    ("tier", "delta", "variant", "depth"),
    [
        (1, False, "a", "tier-1"),
        (1, False, "b", "tier-1"),
        (2, False, "a", "tier-2-a"),
        (2, False, "b", "tier-2-b"),
        (2, True, "a", "tier-2-a"),
        (1, True, "b", "tier-1"),
    ],
)
@pytest.mark.parametrize("blocked", [False, True], ids=["go", "no-go"])
def test_render_and_validate(
    tier: Tier, delta: bool, variant: Variant, depth: str, *, blocked: bool
) -> None:
    fields = FIELDS | {"base_reviewed": BASE_REVIEWED} if delta else FIELDS
    prompt = review_prompt.render(tier, delta, variant, fields)
    skeleton = review_prompt.skeleton(tier, delta, variant, fields)
    assert "schema: 2" not in prompt
    assert "run header lines" not in prompt
    assert "Omit Findings and Suggestions when empty." in prompt
    assert _resource(depth) in prompt
    lens_text = "\n".join(_resource(lens) for lens in LENSES)
    assert f"\n{lens_text}\n" in prompt
    assert "### Go" not in prompt
    assert "- G1 " not in prompt
    assert ("The security lens is mandatory" in prompt) == (tier == 2)
    assert "PULL_REQUEST_REVIEW_CHECKLIST.md" not in prompt
    rule_ids = re.findall(r"^- (FE\d+) ", prompt, re.MULTILINE)
    assert rule_ids == ([f"FE{i}" for i in range(1, 10)] if tier == 2 else [])
    if delta:
        assert prompt.startswith(f"Base-reviewed: {BASE_REVIEWED}\n")
        assert "Judge only the delta" in prompt
        assert "Keep earlier unresolved findings by reference" in prompt
    else:
        assert prompt.startswith(_resource(depth))
        assert "Base-reviewed:" not in prompt
    assert not re.search(r"[{}$]", prompt)

    verdict = "NO-GO" if blocked else "GO"
    header = skeleton.split("---\n", 2)[1].replace(
        "verdict:\n", f"verdict: {verdict}\n"
    )
    findings = (
        "## Findings\n\n- F1: P1 correctness The last saved record disappears. "
        "Occurs when: a caller retries a write.\n\n"
    )
    draft = (
        f"---\n{header}---\n## Summary\n\nThe migration can lose records.\n\n"
        + (findings if blocked else "")
        + "## Verification\n\n- Traced the failed migration.\n"
    )
    doc = review_doc.parse(draft)
    assert doc.head_sha == HEAD
    assert content_review.check_review(doc.body, metadata=doc.metadata) == []


@pytest.mark.parametrize(
    ("tier", "delta", "variant"),
    [
        (1, False, "a"),
        (1, False, "b"),
        (2, False, "a"),
        (2, False, "b"),
        (2, True, "a"),
    ],
)
def test_final_message_verdict(tier: Tier, delta: bool, variant: Variant) -> None:
    fields = FIELDS | {"base_reviewed": BASE_REVIEWED}
    prompt = review_prompt.render(tier, delta, variant, fields)
    assert "`tbhbdev review draft 385`" in prompt
    assert f"set `commit_id` to {HEAD}" in prompt
    assert "`event: APPROVE` for GO" in prompt
    assert "`event: REQUEST_CHANGES` for BLOCK" in prompt
    assert "P0 and P1 require REQUEST_CHANGES" in prompt
    assert "`tbhbdev review check 385 --no-lint`" in prompt
    assert "fix the draft and run the check again, up to 3 tries" in prompt
    assert "After 3 failed tries, stop and print the failing check output" in prompt
    assert "exactly one `.git/tbhbdev-state/review-385.md`" in prompt
    assert "Give one or two sentences of reasons in Summary" in prompt
    assert "matching the review event" in prompt
    assert "Keep the line in the final message only" in prompt
    prompt_lines = prompt.splitlines()
    assert f"VERDICT: GO {HEAD}" in prompt_lines
    assert f"VERDICT: BLOCK {HEAD}" in prompt_lines
    skeleton = review_prompt.skeleton(tier, delta, variant, fields)
    assert "## Summary" in skeleton
    assert "## Verdict" not in skeleton
    assert "VERDICT:" not in skeleton


def test_installed_lens_ids() -> None:
    seen = set()
    for name, prefix in LENSES.items():
        heading, *items = _resource(name).splitlines()
        assert heading == f"### {name.replace('-', ' ').capitalize()}"
        assert 4 <= len(items) <= 8
        for index, item in enumerate(items, start=1):
            match = re.fullmatch(rf"- ({prefix}[1-8]) [^?]+\?", item)
            assert match is not None
            item_id = match[1]
            assert item_id == f"{prefix}{index}"
            assert item_id not in seen
            seen.add(item_id)


@pytest.mark.parametrize(
    ("tier", "delta", "variant", "depth"),
    [
        (1, False, "a", "tier-1"),
        (2, False, "a", "tier-2-a"),
        (2, True, "b", "tier-2-b"),
    ],
)
def test_go_opt_in_renders_once(
    tier: Tier, delta: bool, variant: Variant, depth: str
) -> None:
    fields = FIELDS | {"base_reviewed": BASE_REVIEWED} if delta else FIELDS
    prompt = review_prompt.render(tier, delta, variant, fields, go=True)
    go_text = _resource("go")
    assert prompt.count(go_text) == 1
    assert prompt.count("### Go") == 1
    assert _resource(depth) in prompt
    lens_text = "\n".join(_resource(lens) for lens in LENSES)
    assert f"\n{lens_text}\n{go_text}\n" in prompt
    if delta:
        assert prompt.startswith(f"Base-reviewed: {BASE_REVIEWED}\n")
    assert not re.search(r"[{}$]", prompt)


def test_go_instructions_format() -> None:
    heading, *items = _resource("go").splitlines()
    assert heading == "### Go"
    assert len(items) == 6
    for index, item in enumerate(items, start=1):
        assert re.fullmatch(rf"- G{index} .+\?", item) is not None


@pytest.mark.parametrize("go", [False, True], ids=["generic", "go"])
@pytest.mark.parametrize("delta", [False, True], ids=["initial", "delta"])
def test_design_report_diff_attached_for_generic_and_go(
    *, go: bool, delta: bool
) -> None:
    fields = FIELDS | {"base_reviewed": BASE_REVIEWED} if delta else FIELDS
    diff = (
        "# CLI design report\n\n"
        "| Metric | Base | Head | Difference |\n"
        "| --- | ---: | ---: | ---: |\n"
        "| lines | 10 | 12 | +2 |\n"
    )
    prompt = review_prompt.render(1, delta, "a", fields, go=go, design_report=diff)
    assert f"### Design report\n{diff.strip()}\n" in prompt
    assert "Missing: no matching design-report artifact" not in prompt


@pytest.mark.parametrize("go", [False, True], ids=["generic", "go"])
@pytest.mark.parametrize("delta", [False, True], ids=["initial", "delta"])
def test_design_report_missing_shown_explicitly(*, go: bool, delta: bool) -> None:
    fields = FIELDS | {"base_reviewed": BASE_REVIEWED} if delta else FIELDS
    prompt = review_prompt.render(2, delta, "b", fields, go=go, design_report=None)
    assert (
        f"### Design report\nMissing: no matching design-report artifact for {HEAD}.\n"
        in prompt
    )


def test_archive_preserves_resource_names_and_encoding(
    mocker: MockerFixture, tmp_path: Path
) -> None:
    package = files("tbhbdev.review")
    archive_path = tmp_path / "resources.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        for item in package.joinpath("review_prompt_data").iterdir():
            archive.writestr(f"review_prompt_data/{item.name}", item.read_bytes())
        archive.writestr(
            "review_data/PULL_REQUEST_REVIEW_CHECKLIST.md",
            "---\nescalate:\n  - id: FE9\n"
            "    reason: Check the release boundary.\n---\n",
        )

    with zipfile.ZipFile(archive_path) as archive:

        def package_files(package_name: str) -> zipfile.Path:
            assert package_name == "tbhbdev.review"
            return zipfile.Path(archive)

        read_text = zipfile.Path.read_text

        def read_resource(
            resource: zipfile.Path, *, encoding: str | None = None
        ) -> str:
            assert encoding is not None
            return read_text(resource, encoding=encoding)

        mocker.patch.object(
            review_prompt, "files", autospec=True, side_effect=package_files
        )
        mocker.patch.object(
            zipfile.Path, "read_text", autospec=True, side_effect=read_resource
        )
        fields = FIELDS | {"base_reviewed": BASE_REVIEWED}
        prompt = review_prompt.render(2, delta=True, variant="b", fields=fields)
        assert prompt.startswith(f"Base-reviewed: {BASE_REVIEWED}\n")
        assert "- FE9 Check the release boundary.\n" in prompt


def test_missing_packaged_lens(mocker: MockerFixture, tmp_path: Path) -> None:
    resources = tmp_path / "review_prompt_data"
    resources.mkdir()
    for name in ("common", "tier-1", "correctness"):
        (resources / f"{name}.txt").write_text(_resource(name), encoding="utf-8")

    def package_files(_package: str) -> Path:
        return tmp_path

    mocker.patch.object(
        review_prompt, "files", autospec=True, side_effect=package_files
    )
    with pytest.raises(
        ReviewError, match=r"^Missing review prompt resource: security\.txt$"
    ):
        review_prompt.render(1, delta=False, variant="a", fields=FIELDS)


@pytest.mark.parametrize("name", FIELDS)
def test_missing_field(name: str) -> None:
    fields = FIELDS.copy()
    del fields[name]
    with pytest.raises(ReviewError, match=rf"^Missing review placeholder: {name}$"):
        review_prompt.skeleton(1, delta=False, variant="a", fields=fields)


def test_delta_requires_base_reviewed() -> None:
    for renderer in (review_prompt.render, review_prompt.skeleton):
        with pytest.raises(ReviewError, match=r"^Missing review field: base_reviewed$"):
            renderer(2, delta=True, variant="b", fields=FIELDS)


def test_unknown_fields() -> None:
    fields = FIELDS | {"tier": 2, "extra": "input"}
    with pytest.raises(ReviewError, match=r"^Unknown review fields: extra, tier$"):
        review_prompt.render(1, delta=False, variant="a", fields=fields)


@pytest.mark.parametrize(("tier", "variant"), [(0, "a"), (2, cast("Variant", "c"))])
def test_unsupported_selection(tier: Tier, variant: Variant) -> None:
    message = rf"^Unsupported review tier or variant: {tier}, {variant}$"
    with pytest.raises(ReviewError, match=message):
        review_prompt.skeleton(tier, delta=False, variant=variant, fields=FIELDS)


@pytest.mark.parametrize(
    ("placeholder", "message"),
    [
        ("${unexpected}", "Unknown review placeholder: unexpected"),
        ("${unclosed", "Invalid review placeholder syntax"),
        ("{run}", "Unresolved placeholder in review text"),
        ("$$run", "Unresolved placeholder in review text"),
    ],
)
def test_invalid_template_placeholder(
    mocker: MockerFixture, placeholder: str, message: str
) -> None:
    common = _resource("common").replace("${provider}", placeholder)

    def load(_name: str) -> str:
        return common

    mocker.patch.object(review_prompt, "_load", autospec=True, side_effect=load)
    with pytest.raises(ReviewError, match=rf"^{message}$"):
        review_prompt.skeleton(1, delta=False, variant="a", fields=FIELDS)


@pytest.mark.parametrize("value", ["{provider}", "$provider"])
def test_field_cannot_leave_placeholder(value: str) -> None:
    with pytest.raises(ReviewError, match=r"^Unresolved placeholder in review text$"):
        review_prompt.render(
            1, delta=False, variant="a", fields=FIELDS | {"repo": value}
        )
