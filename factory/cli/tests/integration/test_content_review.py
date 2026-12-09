import json
import subprocess
from pathlib import Path
from typing import cast

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev import cue_runtime
from tbhbdev.content_review import check_review
from tbhbdev.testing.fixtures.cue import review_cue as review_cue  # noqa: PLC0414

_RESOLVE = cue_runtime.resolve

pytestmark = pytest.mark.usefixtures("review_cue")  # noqa: V107

SUMMARY = "## Summary\n\nThe cache preserves the last saved value.\n"
VERIFICATION = "\n## Verification\n\n- Read the cache implementation.\n"
FINDING = (
    "- F1: P1 correctness The cache returns stale values. "
    "Occurs when: a caller saves a record.\n"
)
DEBT = "- F1: P2 design Rename the fixture. It also serves the CLI.\n"
ATTRIBUTION = "\nGenerated-by: LLM harness=codex;model=m1\n"
EXAMPLES = (
    Path(__file__).resolve().parents[2] / "schemas" / "testdata" / "review-bodies"
)
_POSTED = ("Generated-by: LLM ", "<!-- tbhb-review v2 ")
_NAMES = sorted(path.stem for path in EXAMPLES.glob("*.txt"))


def body_with(heading: str, text: str) -> str:
    before = "" if heading == "Summary" else SUMMARY + "\n"
    after = "" if heading == "Verification" else VERIFICATION
    return f"{before}## {heading}\n\n{text}\n{after}"


@pytest.mark.parametrize(
    ("heading", "item", "words", "count"),
    [
        ("Findings", "- F{}: P3 docs ", 30, 8),
        ("Suggestions", "- S{}: ", 25, 5),
        ("Verification", "- ", 20, 6),
    ],
)
def test_review_limits(heading: str, item: str, words: int, count: int) -> None:
    def body(size: int, items: int) -> str:
        prose = "word " * (size - 1) + "word."
        return body_with(
            heading, "\n".join(item.format(n) + prose for n in range(1, items + 1))
        )

    assert not check_review(body(words, count))
    assert check_review(body(words + 1, 1))
    assert check_review(body(1, count + 1))


def test_summary_counts_words_instead_of_characters() -> None:
    long_sentence = (
        "Independent verification establishes conformance between implementation "
        "and documented expectations by exercising representative interactions "
        "across configurations, workloads, operating environments, and deployment "
        "scenarios before gradual production rollout begins."
    )
    assert len(long_sentence.split()) == 26
    assert len(long_sentence) > 250
    assert not check_review(body_with("Summary", long_sentence))
    assert not check_review(body_with("Summary", "A " + "a " * 38 + "day."))


@pytest.mark.parametrize(
    "summary",
    [
        "A " + "a " * 39 + "day.",
        "The tests passed. The cache stays warm. Retries are safe.",
        "The driver validates the request. `pytest` passed. The host posts the review.",
        "The driver validates the request. retries passed. The host posts the review.",
        "The driver validates the request. 3 tests passed. The host posts the review.",
        "é" * 4097,
    ],
)
def test_summary_refuses_excess_words_sentences_or_size(summary: str) -> None:
    assert check_review(body_with("Summary", summary)) == [
        "Write one Summary paragraph of one or two sentences and at most 40 words"
    ]


@pytest.mark.parametrize(
    "summary",
    [
        "Go-based fixtures cover the parser",
        "Go, Python, and Rust use the same fixture.",
        "Block the build when the request is invalid.",
        'The parser accepts "Retry?" as a label. Tests cover it.',
        "The parser accepts `Retry?` as a label. Tests cover it.",
        "The parser preserves `Retry? yes` as a single string. Tests cover it.",
        "The parser preserves “Retry? yes” as a single string. Tests cover it.",
        (
            "The parser preserves \u2018Retry? yes\u2019 as a single string. "
            "Tests cover it."
        ),
        (
            "The parser preserves \u2018Don\u2019t retry? yes\u2019 as a string. "
            "Tests cover it."
        ),
        "The handler returns the `APPROVE` enum.",
        "The handler checks each result, e.g. a stale value. Retries preserve it.",
        "The handler checks labels, e.g. Ready or Saved. Retries preserve them.",
        'The handler reports "Saved." The cache keeps the result.',
        'Retries are safe. The handler reports "Saved." The cache keeps the result.',
        "Dr. Lee inspected the cache. It keeps the result.",
        "Dr. Lee tested warm vs. cold caches. `pytest` passed.",
        "The handler recognizes `VERDICT: GO`.",
        "Decision: approve the change after the cache check.",
        "Verdict: Hold. The driver skips validation.",
        "The handler returns HOLD while the cache warms.",
        "The cache is warm. HOLD applies to stale requests.",
    ],
)
def test_summary_accepts_prose_without_interpreting_it(summary: str) -> None:
    assert not check_review(body_with("Summary", summary))


@pytest.mark.parametrize(
    "verdict",
    [
        "GO",
        "NO-GO",
        "APPROVE",
        "BLOCK",
        "HOLD",
        "REQUEST_CHANGES",
        "Decision: approve.",
        "VERDICT: NO-GO",
        "Verdict: Go.",
        "**APPROVE**",
    ],
)
@pytest.mark.parametrize(
    "surrounding", ["{}", "The tests ran.\n{}\nThe cache was warm."]
)
def test_summary_rejects_bare_and_prefixed_verdicts(
    verdict: str, surrounding: str
) -> None:
    assert check_review(body_with("Summary", surrounding.format(verdict))) == [
        "Remove the standalone verdict line from Summary"
    ]


@pytest.mark.parametrize(
    "summary",
    [
        "GO. The driver validates the request.",
        "NO-GO: The cache returns a stale value.",
        "NO-GO because the cache returns a stale value.",
        "Decision: APPROVE. The driver validates the request.",
        "vErDiCt: HOLD until the cache is warm.",
    ],
)
def test_summary_rejects_leading_verdict_with_reasons(summary: str) -> None:
    assert check_review(body_with("Summary", summary)) == [
        "Remove the standalone verdict line from Summary"
    ]


@pytest.mark.parametrize(
    "summary",
    [
        "The driver validates the request.\nRun: review-build",
        "**Provider:** codex",
        "The driver checked the judged head.",
        "The driver checked commit a123456.",
        f"The driver checked `{'a' * 40}`.",
    ],
)
def test_summary_rejects_review_stamps(summary: str) -> None:
    assert check_review(body_with("Summary", summary))


@pytest.mark.parametrize("verdict", ["GO", "BLOCK"])
def test_verification_refuses_standalone_verdict_line(verdict: str) -> None:
    assert check_review(
        (SUMMARY + VERIFICATION + f"\nVERDICT: {verdict}\n").replace("\n", "\r\n")
    ) == ["Remove the standalone verdict line from Verification"]


@pytest.mark.parametrize("evidence", ["src/app.py:4", "`src/app.py:4`"])
def test_review_accepts_path_line_evidence(evidence: str) -> None:
    body = body_with(
        "Findings",
        f"- F1: P1 correctness {evidence} returns stale values. "
        "Occurs when: a caller saves a record.",
    )
    assert not check_review(body, event="REQUEST_CHANGES")


@pytest.mark.parametrize("clause", ["", " Occurs when:", " Occurs when: ."])
def test_p1_requires_a_nonempty_occurs_when_clause(clause: str) -> None:
    body = body_with("Findings", f"- F1: P1 correctness The cache is stale.{clause}")
    assert "Occurs when:" in check_review(body, event="REQUEST_CHANGES")[0]


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (VERIFICATION, "Add a Summary section"),
        (SUMMARY, "Add a Verification section"),
        (
            VERIFICATION + SUMMARY,
            "Use Summary, optional Findings and Suggestions, then Verification",
        ),
    ],
)
def test_review_reports_section_order(body: str, message: str) -> None:
    assert check_review(body) == [message]


@pytest.mark.parametrize("metadata", [{}, {"verdict": "GO", "repo": "invalid"}])
def test_review_reports_invalid_schema_two_metadata(
    metadata: dict[str, object],
) -> None:
    assert check_review(SUMMARY + VERIFICATION, metadata=metadata) == [
        "Correct the schema 2 review frontmatter"
    ]


@pytest.mark.parametrize(
    ("heading", "items"),
    [
        ("Findings", "- F1: P0 security Fix it.\n- F3: P2 test Write a test."),
        ("Findings", "- F1: P1 bug Fix it."),
        ("Findings", "- F1: P2 test **CI** is green."),
        ("Findings", "- F1: P2 test CI is green!"),
        ("Suggestions", "- S1: Add an example.\n- S3: Improve the label."),
        ("Suggestions", "- V1: Add an example."),
        ("Verification", "1. Read the cache."),
        ("Verification", "- V1: Read the cache."),
        ("Verification", "- [x] Read the cache."),
        ("Verification", "- Read the cache.\n\nA paragraph."),
        ("Verification", "- Read the cache.\nRun: review-build"),
        ("Verification", "- Read the cache.\n- Checked commit a123456."),
    ],
)
def test_review_rejects_invalid_items(heading: str, items: str) -> None:
    assert check_review(body_with(heading, items))


@pytest.mark.parametrize(
    ("event", "item", "refused"),
    [
        ("APPROVE", DEBT, False),
        ("APPROVE", FINDING, True),
        ("COMMENT", FINDING, True),
        ("REQUEST_CHANGES", FINDING, False),
        ("REQUEST_CHANGES", FINDING.replace("P1", "P0"), False),
        ("REQUEST_CHANGES", DEBT, True),
        ("REQUEST_CHANGES", "", True),
    ],
)
def test_review_event_matches_severity(event: str, item: str, *, refused: bool) -> None:
    findings = f"\n## Findings\n\n{item}" if item else ""
    problems = check_review(SUMMARY + findings + VERIFICATION, event=event)
    assert bool(problems) == refused


def test_posted_review_requires_a_mark_on_cited_findings() -> None:
    finding = "- F1: P2 design `cache.py:1` duplicates the default."
    body = body_with("Findings", finding) + ATTRIBUTION
    assert check_review(body, event="APPROVE", posted=True) == [
        (
            "Findings: Move an anchored finding to an inline comment, "
            "or mark it not anchored"
        )
    ]
    marked = finding + " (not anchored: line not in the diff)"
    assert not check_review(body_with("Findings", marked) + ATTRIBUTION, posted=True)


@pytest.mark.parametrize("priority", ["P0", "P1"])
def test_posted_review_counts_inline_blockers(priority: str) -> None:
    gap = DEBT.replace("F1:", "F3:")
    count = f"Inline findings: 1 ({priority} correctness 1)."
    body = body_with("Findings", f"{count}\n\n{gap}") + ATTRIBUTION
    assert not check_review(body, event="REQUEST_CHANGES", posted=True)
    assert check_review(body, event="APPROVE", posted=True) == [
        "Findings: P0 and P1 findings require REQUEST_CHANGES"
    ]
    assert check_review(body_with("Findings", f"{count}\n\n{gap}"))
    assert check_review(body_with("Findings", gap))


def test_posted_review_reports_an_invalid_count() -> None:
    body = body_with("Findings", "Inline findings: 1 (P1 correctness).") + ATTRIBUTION
    assert check_review(body, posted=True) == [
        (
            "Use an inline findings count, Findings bullets with severity and "
            "kind, or both with the count first"
        )
    ]


def test_check_review_reports_normalization_refusal() -> None:
    assert check_review("## <!-- invisible -->\n") == [
        "Section headings must have visible text"
    ]


def test_check_review_reports_missing_cue(mocker: MockerFixture) -> None:
    def missing(_root: Path | None = None) -> Path:
        message = "cue 0.18.0 is not installed"
        raise cue_runtime.CUEError(message)

    mocker.patch.object(cue_runtime, "resolve", autospec=_RESOLVE, side_effect=missing)
    assert check_review(SUMMARY + VERIFICATION) == [
        "Review validation could not run: cue 0.18.0 is not installed"
    ]


def test_check_review_runs_the_cue_the_checkout_pins(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, tmp_path: Path
) -> None:
    real = Path(cue_runtime.resolve())
    top = tmp_path / "checkout"
    top.mkdir()
    (top / "mise.toml").write_text('[tools]\ncue = "0.18.0"\n', encoding="utf-8")
    installed = tmp_path / "mise/installs/cue/0.18.0/cue"
    installed.parent.mkdir(parents=True)
    installed.symlink_to(real)
    monkeypatch.chdir(top)
    monkeypatch.setenv("MISE_DATA_DIR", str(tmp_path / "mise"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "empty"))
    mocker.patch.object(cue_runtime, "resolve", autospec=_RESOLVE, side_effect=_RESOLVE)
    assert cue_runtime.resolve() == installed
    assert check_review(SUMMARY + VERIFICATION) == []


def test_check_review_reports_silent_failure(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    def quiet(*_args: object, **kwargs: object) -> subprocess.CompletedProcess[bytes]:
        assert kwargs["stdout"] == subprocess.PIPE
        assert kwargs["stderr"] == subprocess.PIPE
        assert kwargs["check"] is False
        assert kwargs["timeout"] == 10
        return subprocess.CompletedProcess(["cue"], 1, stdout=b"", stderr=b"\n")

    mocker.patch.object(
        cue_runtime, "resolve", autospec=_RESOLVE, return_value=Path("cue")
    )
    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", quiet)
    assert check_review(SUMMARY + VERIFICATION) == ["Review validation failed"]


def test_check_review_reports_timeout(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    def slow(argv: list[str], **_kwargs: object) -> subprocess.CompletedProcess[bytes]:
        raise subprocess.TimeoutExpired(argv, 10)

    mocker.patch.object(
        cue_runtime, "resolve", autospec=_RESOLVE, return_value=Path("cue")
    )
    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", slow)
    assert check_review(SUMMARY + VERIFICATION) == [
        "Review validation could not run: cue timed out after 10 seconds"
    ]


def test_check_review_reports_missing_executable(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> None:
    def missing(
        *_args: object, **_kwargs: object
    ) -> subprocess.CompletedProcess[bytes]:
        raise FileNotFoundError

    mocker.patch.object(
        cue_runtime, "resolve", autospec=_RESOLVE, return_value=Path("cue")
    )
    monkeypatch.setattr("tbhbdev.support.process.subprocess.run", missing)
    assert check_review(SUMMARY + VERIFICATION) == [
        "Review validation could not run: cue was not found"
    ]


@pytest.mark.parametrize("name", _NAMES)
def test_review_body_example(name: str) -> None:
    assert _NAMES
    body = (EXAMPLES / f"{name}.txt").read_text(encoding="utf-8")
    raw = (EXAMPLES / f"{name}.json").read_text(encoding="utf-8")
    expected = cast("dict[str, object]", json.loads(raw))
    if expected.get("crlf"):
        body = body.replace("\n", "\r\n")
    if expected.get("superseded"):
        assert body.startswith("SUPERSEDED:")
        body = body.split("\n", 1)[1]
    posted = any(line.startswith(_POSTED) for line in body.splitlines())
    problems = check_review(body, posted=posted)
    assert bool(problems) != bool(expected["valid"]), f"{name}: {problems}"


@pytest.mark.parametrize(
    "fixture",
    sorted((EXAMPLES.parent / "analytics-settings").glob("*.toml")),
    ids=lambda path: path.stem,
)
def test_analytics_schema_matches_shared_fixture(fixture: Path) -> None:
    done = subprocess.run(
        [
            str(cue_runtime.resolve()),
            "vet",
            "-c",
            "-d",
            "#Analytics",
            "analytics.cue",
            str(fixture),
        ],
        cwd=EXAMPLES.parents[1],
        capture_output=True,
        check=False,
        timeout=30,
    )
    assert (done.returncode == 0) is fixture.stem.startswith("valid_"), done.stderr
