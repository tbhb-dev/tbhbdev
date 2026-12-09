"""Check the Go brief comparison, its ablations and the activation gate."""

from typing import TYPE_CHECKING

import pytest

from tbhbdev.review import review_eval
from tbhbdev.support import go_activation, go_brief_sections

if TYPE_CHECKING:
    from pathlib import Path

FROZEN = "a" * 40
SECTIONS = review_eval.go_sections()
DIGEST = "print-1"


def _runs(
    generic: tuple[int, int, int],
    go: tuple[int, int, int],
    *,
    worse: tuple[str, ...] = (),
) -> list[review_eval.Run]:
    """Score two tasks per arm; ablating a section in `worse` adds a violation."""
    runs = []
    for task in ("env-read", "synctest"):
        runs.append(review_eval.Run("generic", task, *generic))
        runs.append(review_eval.Run("go", task, *go))
        for section in SECTIONS:
            extra = 1 if section in worse else 0
            runs.append(
                review_eval.Run(
                    f"without-{section}",
                    task,
                    go[0] + extra,
                    go[1],
                    go[2],
                )
            )
    return runs


def _compare(
    generic: tuple[int, int, int],
    go: tuple[int, int, int],
    *,
    worse: tuple[str, ...] = (),
) -> go_activation.Comparison:
    return review_eval.compare(FROZEN, DIGEST, _runs(generic, go, worse=worse))


def test_sections_come_from_the_go_lens() -> None:
    assert SECTIONS == ("G1", "G2", "G3", "G4", "G5", "G6")


def test_comparison_scores_both_arms_and_each_ablation() -> None:
    result = _compare((4, 6, 1000), (1, 4, 1400), worse=("G2", "G5"))
    assert result.frozen == FROZEN
    assert result.generic == go_activation.Totals(8, 12, 2000)
    assert result.go == go_activation.Totals(2, 8, 2800)
    assert set(result.ablations) == set(SECTIONS)
    assert result.ablations["G2"] == go_activation.Totals(4, 8, 2800)
    assert result.ablations["G1"] == result.go
    assert result.cuttable == ("G1", "G3", "G4", "G6")
    assert result.passed


@pytest.mark.parametrize(
    ("generic", "go", "passed"),
    [
        ((2, 6, 1000), (2, 6, 1500), True),
        ((2, 6, 1000), (2, 6, 1501), False),
        ((2, 6, 1000), (3, 6, 1000), False),
        ((2, 6, 1000), (2, 7, 1000), False),
    ],
)
def test_gate_compares_violations_rounds_and_tokens(
    generic: tuple[int, int, int], go: tuple[int, int, int], *, passed: bool
) -> None:
    assert _compare(generic, go).passed is passed


def test_unmatched_or_incomplete_runs_are_refused() -> None:
    runs = _runs((1, 1, 10), (1, 1, 10))
    with pytest.raises(review_eval.EvalError, match="without-G6"):
        review_eval.compare(FROZEN, DIGEST, [r for r in runs if r.arm != "without-G6"])
    with pytest.raises(review_eval.EvalError, match="same tasks"):
        review_eval.compare(FROZEN, DIGEST, runs[1:])
    go_repeat = next(r for r in runs if r.arm == "go")
    with pytest.raises(review_eval.EvalError, match="same number of times"):
        review_eval.compare(FROZEN, DIGEST, [*runs, go_repeat])
    with pytest.raises(review_eval.EvalError, match="Unknown arm"):
        review_eval.compare(FROZEN, DIGEST, [*runs, review_eval.Run("x", "t", 0, 0, 0)])


def test_activation_needs_a_passing_comparison(tmp_path: Path) -> None:
    state = tmp_path / "go-briefs.json"
    assert not go_activation.is_active(state, DIGEST)
    review_eval.save(state, _compare((2, 6, 1000), (3, 6, 1000)))
    with pytest.raises(review_eval.EvalError, match="did not pass"):
        review_eval.activate(state, DIGEST)
    assert not go_activation.is_active(state, DIGEST)
    review_eval.save(state, _compare((2, 6, 1000), (2, 6, 1000)))
    assert not go_activation.is_active(state, DIGEST)
    review_eval.activate(state, DIGEST)
    assert go_activation.is_active(state, DIGEST)


def test_activation_needs_a_comparison(tmp_path: Path) -> None:
    with pytest.raises(review_eval.EvalError, match="No comparison"):
        review_eval.activate(tmp_path / "go-briefs.json", DIGEST)


def test_a_changed_standard_or_template_turns_the_switch_off(tmp_path: Path) -> None:
    state = tmp_path / "go-briefs.json"
    review_eval.save(state, _compare((2, 6, 1000), (2, 6, 1000)))
    review_eval.activate(state, DIGEST)
    assert not go_activation.is_active(state, "other")
    with pytest.raises(review_eval.EvalError, match="Rerun"):
        review_eval.activate(state, "other")


def test_fingerprint_follows_templates_and_standards() -> None:
    base = go_activation.fingerprint("standard")
    assert base == go_activation.fingerprint("standard")
    assert base != go_activation.fingerprint("standard", "more")
    assert base != go_activation.fingerprint("changed")


def test_fingerprint_follows_the_go_build_sections(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    base = go_activation.fingerprint("standard")
    sections = dict(go_brief_sections.SECTIONS)
    sections["build"] = ("Go build", "changed")
    monkeypatch.setattr(go_brief_sections, "SECTIONS", sections)
    assert go_activation.fingerprint("standard") != base


def test_live_reads_the_standards_of_the_checkout(tmp_path: Path) -> None:
    standards = tmp_path / "root" / "docs" / "standards"
    standards.mkdir(parents=True)
    state = tmp_path / "go-briefs.json"
    assert not go_activation.live(tmp_path / "root", state)
    texts = (standards / n for n in go_brief_sections.STANDARDS)
    for page in texts:
        page.write_text("rules\n", encoding="utf-8")
    digest = go_activation.fingerprint(
        *(
            (standards / n).read_text("utf-8") if (standards / n).exists() else ""
            for n in go_brief_sections.STANDARDS + go_brief_sections.CLI_STANDARDS
        )
    )
    review_eval.save(
        state, review_eval.compare(FROZEN, digest, _runs((2, 6, 9), (2, 6, 9)))
    )
    review_eval.activate(state, digest)
    assert go_activation.live(tmp_path / "root", state)
    (standards / "go.md").write_text("changed\n", encoding="utf-8")
    assert not go_activation.live(tmp_path / "root", state)
