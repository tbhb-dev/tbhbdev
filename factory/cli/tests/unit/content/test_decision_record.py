from dataclasses import dataclass, field, replace
from datetime import date
from typing import cast, override
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest
lazy from pytest_mock import MockerFixture

from tbhbdev.content import issues as cw
from tbhbdev.content.decision_record import (
    REVERSIBILITY_FIELD,
    DecisionDates,
    DecisionLinks,
    DecisionRecord,
    Refused,
    check_decision_record,
    deserialize_records,
    serialize_records,
    write_decision_record,
)
from tbhbdev.content.issue import link_edges
from tbhbdev.content.issue.journal import IssueJournal, request_digest
from tbhbdev.content.model import render_issue_body
from tbhbdev.testing.fakes.native_status import (
    NativeStatusClient,
    duplicate_reply,
    status_reply,
)
lazy from tbhbdev.support.json import Json

RECORD = """\
# Use a shared decision log

## Context

Teams need a place to find decisions.

## Decision

Keep decisions in a shared log.

## Consequences

Teams can link to decisions directly.
"""


def _words(count: int) -> str:
    return " ".join(["word"] * count)


def _options(content: str) -> str:
    return RECORD.replace(
        "## Consequences", f"## Options considered\n\n{content}\n\n## Consequences"
    )


def _record_with_counts(context: int, decision: int, consequences: int) -> str:
    return (
        "# Use shared decision logs\n\n## Context\n\n"
        f"{_words(context)}\n\n## Decision\n\n{_words(decision)}"
        f"\n\n## Consequences\n\n{_words(consequences)}"
    )


def test_decision_record_accepts_visible_words_and_single_line_paragraphs() -> None:
    markdown = (
        RECORD.replace("Use a shared decision log", "Use a [shared log][log]")
        .replace(
            "Keep decisions in a shared log.",
            '"Decision log" names the shared file.\n\nUse `records`.',
        )
        .replace("## Context", "Context\n-------")
        + '\n[log]: https://example.test/log "Shared log"\n'
    )
    assert check_decision_record(markdown) == []


def test_decision_record_accepts_word_limits() -> None:
    markdown = _record_with_counts(150, 120, 150).replace(
        "## Consequences",
        f"## Options considered\n\n- {_words(25)}\n- two\n- three\n"
        "- four\n- last option\n\n## Consequences",
    )
    assert check_decision_record(markdown) == []
    assert check_decision_record(
        markdown.replace("- last option", "- last option remains")
    ) == ["Record body exceeds 450 words"]


@pytest.mark.parametrize(
    ("counts", "refusal"),
    [
        ((151, 120, 150), "Context exceeds 150 words"),
        ((150, 121, 150), "Decision exceeds 120 words"),
        ((150, 120, 151), "Consequences exceeds 150 words"),
    ],
)
def test_decision_record_section_limits(
    counts: tuple[int, int, int], refusal: str
) -> None:
    assert check_decision_record(_record_with_counts(*counts)) == [refusal]


@pytest.mark.parametrize(
    ("markdown", "refusal"),
    [
        ("", "Markdown must start with a nonempty level-one ATX heading"),
        (
            "## Context\n\n" + RECORD,
            "Markdown must start with a nonempty level-one ATX heading",
        ),
        (RECORD.replace("## Context", "##"), "Section headings must have visible text"),
        (
            RECORD.replace("Use a shared decision log", "Use shared logs"),
            "Title needs at least 4 words",
        ),
        (
            RECORD.replace("decision log", "decision log:", 1),
            "End the title without a colon or question mark",
        ),
        (
            RECORD.replace("decision log", "**decision log?**", 1),
            "End the title without a colon or question mark",
        ),
        (
            RECORD.replace("Use a shared decision log", '"Use a shared decision log"'),
            "Start the title without a quoted sentence",
        ),
    ],
)
def test_decision_record_title_and_normalization(markdown: str, refusal: str) -> None:
    assert check_decision_record(markdown) == [refusal]


@pytest.mark.parametrize(
    "markdown",
    [
        RECORD.replace("## Context\n\nTeams need a place to find decisions.\n\n", ""),
        RECORD.replace("## Decision", "## Context").replace(
            "## Context", "## Decision", 1
        ),
        RECORD.replace("## Consequences", "## Consequence"),
        RECORD.replace("## Context", "## context"),
        RECORD + "\n## Context\n",
        _options("- Keep a log.").replace("## Options considered", "## Extra"),
        RECORD.replace(
            "## Decision", "## Options considered\n\n- Keep a log.\n\n## Decision"
        ),
        RECORD.replace("## Context", "Intro text\n\n## Context"),
    ],
)
def test_decision_record_requires_section_order(markdown: str) -> None:
    assert check_decision_record(markdown) == [
        (
            "Use these H2 sections in order: Context, Decision, "
            "optional Options considered, Consequences"
        )
    ]


@pytest.mark.parametrize(
    ("markdown", "refusals"),
    [
        (
            RECORD + "\n### Details\n",
            ["Use headings only for the H1 title and H2 sections"],
        ),
        (
            RECORD + "\n# Add another main heading\n",
            ["Use headings only for the H1 title and H2 sections"],
        ),
        (
            RECORD + "\n> ## Quoted heading\n",
            [
                "Use headings only for the H1 title and H2 sections",
                "Remove block quotes",
            ],
        ),
        (RECORD + "\n| A | B |\n| - | - |\n", ["Remove tables"]),
        (RECORD + "\n```\n```\n", ["Remove code blocks"]),
        (RECORD + "\n    code\n", ["Remove code blocks"]),
        (RECORD + "\n> Quoted prose.\n", ["Remove block quotes"]),
    ],
)
def test_decision_record_rejects_blocks(markdown: str, refusals: list[str]) -> None:
    assert check_decision_record(markdown) == refusals


@pytest.mark.parametrize(
    ("content", "refusals"),
    [
        ("", []),
        ("- Keep a log.\n\n* Keep a wiki.", []),
        ("Consider a wiki.", ["Options considered must use flat bullet lists"]),
        ("1. Consider a wiki.", ["Options considered must use flat bullet lists"]),
        (
            "- Keep a log.\n  - Link the log.",
            ["Options considered must use flat bullet lists"],
        ),
        ("- Keep a log.\n" * 6, ["Options considered exceeds 5 bullets"]),
        (
            f"- Short option.\n\n* {_words(26)}",
            ["Option 2 exceeds 25 words"],
        ),
        (
            '- **"Use a wiki."** — a suggestion\n- Keep a log\n  with links.',
            [
                "Line 13: start the line without a quoted sentence",
                "Line 14: write each paragraph on one source line",
            ],
        ),
    ],
)
def test_decision_record_options(content: str, refusals: list[str]) -> None:
    assert check_decision_record(_options(content)) == refusals


@pytest.mark.parametrize("newline", ["\n", "\r\n", "\r"])
def test_decision_record_rejects_wrapping(newline: str) -> None:
    markdown = RECORD.replace(
        "Teams need a place to find decisions.", 'Teams need a log.  \n"Use a log."'
    )
    assert check_decision_record(markdown.replace("\n", newline)) == [
        "Line 5: write each paragraph on one source line",
        "Line 5: start the line without a quoted sentence",
    ]


@pytest.mark.parametrize("last_line", ["X", "\u00a0"])
def test_decision_record_checks_the_source_line(last_line: str) -> None:
    markdown = RECORD.replace(
        "Teams need a place to find decisions.", f"Teams need a log.\n{last_line}"
    )
    assert check_decision_record(markdown) == [
        "Line 5: write each paragraph on one source line"
    ]


@pytest.mark.parametrize(
    "text",
    [
        '"Build a log," the team said.',
        "“Build a log.”",
        "'Build a log.'",
        "&#8216;Build a log.&#8217;",
    ],
)
def test_decision_record_rejects_quoted_sentences(text: str) -> None:
    assert check_decision_record(
        RECORD.replace("Teams need a place to find decisions.", text)
    ) == ["Line 5: start the line without a quoted sentence"]


def _make_record(
    record_id: str,
    *,
    status: str = "decided",
    reversible: bool = True,
    basis: tuple[str, ...] = (
        "pr:42",
        "commit:0123456789abcdef0123456789abcdef01234567",
    ),
    links: DecisionLinks | None = None,
) -> DecisionRecord:
    return DecisionRecord(
        id=record_id,
        status=status,
        reversible=reversible,
        decider="tbhb",
        decided_by="Tony Burns <tbhb@example.test>",
        dates=DecisionDates(decided="2026-12-06", created="2026-12-05"),
        basis=basis,
        undo="Revert the pull request.",
        links=DecisionLinks() if links is None else links,
    )


def test_decision_record_status_and_reversibility_field() -> None:
    reversible_record = _make_record("decision:1", status="decided", reversible=True)
    irreversible_record = _make_record(
        "decision:2", status="superseded", reversible=False
    )

    assert reversible_record.type == "Decision"
    assert reversible_record.status == "decided"
    assert reversible_record.project_fields() == {REVERSIBILITY_FIELD: "reversible"}
    assert irreversible_record.project_fields() == {REVERSIBILITY_FIELD: "irreversible"}

    with pytest.raises(Refused):
        _make_record("decision:3", status="Decided")
    with pytest.raises(Refused):
        _make_record("decision:4", status="unknown")


def test_decision_record_private_receipt_keeps_decider_and_decided_by_raw() -> None:
    record = DecisionRecord(
        id="decision:1",
        status="decided",
        reversible=True,
        decider="  Role: Operator  ",
        decided_by="  @tbhb (raw-id: 123)  ",
        dates=DecisionDates(decided="2026-12-06", created="2026-12-05"),
        basis=("pr:42",),
        undo="Revert the pull request.",
    )
    receipt = record.private_receipt()
    assert receipt["decider"] == "  Role: Operator  "
    assert receipt["decided_by"] == "  @tbhb (raw-id: 123)  "


def test_decision_record_accepts_valid_evidence_prefixes() -> None:
    for entry in (
        "pr:42",
        "commit:0123456789abcdef0123456789abcdef01234567",
        "run:98765",
        "issue:12",
        "decision:0007",
        "report:2026-12-06-audit",
    ):
        assert _make_record("decision:1", basis=(entry,)).basis == (entry,)


def test_decision_record_rejects_invalid_evidence() -> None:
    for entry in (
        "url:https://example.test",
        "pr:",
        "commit:HEAD",
        "commit:main",
        "commit:xyz1234",
        "issue",
        "run:123 456",
    ):
        with pytest.raises(Refused):
            _make_record("decision:1", basis=(entry,))


def test_decision_record_links_round_trip_both_directions() -> None:
    d1 = _make_record("decision:1", status="decided")
    d2 = _make_record(
        "decision:2",
        status="amended",
        links=DecisionLinks(amends=("decision:1",)),
    )
    d3 = _make_record(
        "decision:3",
        status="decided",
        links=DecisionLinks(
            supersedes=("decision:1", "decision:99"), resolves=("issue:99",)
        ),
    )

    store = write_decision_record({}, d1)
    store = write_decision_record(store, d2)
    store = write_decision_record(store, d3)

    round_tripped = deserialize_records(serialize_records(store))

    assert round_tripped["decision:1"].links.amended_by == ("decision:2",)
    assert round_tripped["decision:1"].links.superseded_by == ("decision:3",)
    assert round_tripped["decision:2"].links.amends == ("decision:1",)
    assert round_tripped["decision:3"].links.supersedes == ("decision:1", "decision:99")
    assert round_tripped["decision:3"].links.resolves == ("issue:99",)
    assert round_tripped["issue:99"].links.resolved_by == ("decision:3",)
    assert round_tripped["decision:1"].private_receipt()["decided_by"] == (
        "Tony Burns <tbhb@example.test>"
    )


def test_decision_record_issue_backlinks_survive_repeat_and_shared_writes() -> None:
    resolves = DecisionLinks(resolves=("issue:99",))
    d3 = _make_record("decision:3", links=resolves)
    d4 = _make_record("decision:4", links=resolves)

    store = write_decision_record({}, d3)
    store = write_decision_record(store, d4)
    store = write_decision_record(store, d4)
    store = write_decision_record(store, d3)

    round_tripped = deserialize_records(serialize_records(store))
    assert round_tripped["issue:99"].links.resolved_by == ("decision:3", "decision:4")


def test_decision_record_rejects_invalid_payloads() -> None:
    for build in (
        lambda: DecisionDates(decided="bad"),
        lambda: replace(_make_record("decision:1"), decider=" "),
        lambda: replace(_make_record("decision:1"), type="Other"),
        lambda: DecisionDates.from_dict({}),
        lambda: DecisionDates.from_dict({"decided": "2026-12-06", "created": 1}),
        lambda: DecisionLinks.from_dict({"amends": "bad"}),
        lambda: DecisionRecord.from_dict({}),
        lambda: deserialize_records('{"x": {"entry": "links"}}'),
        lambda: deserialize_records("[]"),
    ):
        with pytest.raises(Refused):
            build()


DECIDED = cw.IssueRef("example", "demo", 7)
LATER = cw.IssueRef("example", "demo", 9)
ELSEWHERE = cw.IssueRef("example", "other", 3)
DAY = date(2026, 12, 1)


def record(status: str = "active", by: str = "tbhb", **extra: object) -> Json:
    values: Json = {
        "status": status,
        "decided_by": by,
        "dates": {"decided": "2026-11-01"},
    }
    return {"state": "open", "body": render_issue_body("# Ruling", values | extra)}


@dataclass
class DecisionClient:
    issues: dict[str, Json]
    visibility: dict[str, str] = field(
        default_factory=lambda: {"demo": "private", "other": "private"}
    )
    comments: list[Json] = field(default_factory=list)
    writes: list[tuple[str, str]] = field(default_factory=list)
    fail_on: int | None = None
    native: NativeStatusClient = field(default_factory=NativeStatusClient)

    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        repo = path.split("/")[3]
        if path.count("/") == 3:
            return {"visibility": self.visibility[repo], "full_name": f"example/{repo}"}
        if method == "GET" and "/comments" in path:
            return cast("Json", cast("object", list(self.comments)))
        if method == "GET":
            num = int(path.rsplit("/", 1)[1])
            return {"id": num, "node_id": f"N:{path}", **self.issues[path]}
        self.writes.append((method, path))
        if method == "POST":
            self.comments.append({"id": len(self.comments) + 1, **(payload or {})})
        else:
            self.issues[path] |= payload or {}
            if isinstance(payload, dict) and "state_reason" in payload:
                self.native.state_reason = str(payload["state_reason"]).upper()
        if self.fail_on == len(self.writes) - 1:
            msg = "interrupted"
            raise OSError(msg)
        return self.comments[-1] if method == "POST" else {}

    def graphql(self, query: str, variables: Json) -> Json:
        return self.native.graphql(query, variables)


def values(api: DecisionClient, ref: cw.IssueRef) -> Json:
    return cast("Json", cw.split_issue_record(str(api.issues[ref.path]["body"]))[1])


def change(
    verb: str = "supersede", **over: object
) -> cw.issue_decision_validity.Change:
    fields = {
        "verb": verb,
        "ruling": DECIDED,
        "successor": None if verb in {"withdraw", "expire"} else LATER,
        "effective": DAY,
        "reason": "clearer",
        "request_id": "req-1",
    }
    return cw.issue_decision_validity.Change(**(fields | over))  # type: ignore[arg-type]


def pair() -> DecisionClient:
    return DecisionClient({DECIDED.path: record(), LATER.path: record()})


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("message", "build", "asked"),
    [
        ("replace itself", pair, change(successor=DECIDED)),
        (
            "not an active",
            lambda: DecisionClient(
                {DECIDED.path: record("revoked"), LATER.path: record()}
            ),
            change(),
        ),
        (
            "cycle",
            lambda: DecisionClient(
                {
                    DECIDED.path: record(links={"amends": ["issue:example/demo#9"]}),
                    LATER.path: record(),
                }
            ),
            change(),
        ),
        (
            "operator",
            lambda: DecisionClient(
                {DECIDED.path: record(), LATER.path: record(by="agent")}
            ),
            change(),
        ),
        ("precedes", pair, change(effective=date(2026, 10, 1))),
        (
            "private",
            lambda: DecisionClient(
                {DECIDED.path: record(), ELSEWHERE.path: record()},
                {"demo": "private", "other": "public"},
            ),
            change(successor=ELSEWHERE),
        ),
    ],
)
def test_refusals_write_nothing(
    message: str,
    build: Callable[[], DecisionClient],
    asked: cw.issue_decision_validity.Change,
) -> None:
    api = build()
    with pytest.raises(cw.Refused, match=message):
        cw.change_decision(asked, client=api)
    assert api.writes == []


@pytest.mark.usefixtures("private_issue_scans")
def test_unrelated_links_do_not_block_a_change() -> None:
    link = "issue:example/demo#11"
    links = {"supersedes": ["bad", link], "amends": [link]}
    path = cw.IssueRef("example", "demo", 11).path
    api = DecisionClient(
        {DECIDED.path: record(links=links), LATER.path: record(), path: record()}
    )
    cw.change_decision(change(), client=api)
    assert api.writes


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("lost", [0, 2])
def test_interrupted_request_resumes_with_one_note(lost: int) -> None:
    api = pair()
    api.fail_on = lost
    with pytest.raises(OSError, match="interrupted"):
        cw.change_decision(change(), client=api)
    assert values(api, LATER)["pending_steps"]
    api.fail_on = None
    cw.change_decision(change(), client=api)
    cw.change_decision(change(), client=api)
    assert len(api.comments) == 1
    assert values(api, DECIDED)["links"] == {"superseded_by": ["issue:example/demo#9"]}
    assert values(api, LATER)["links"] == {"supersedes": ["issue:example/demo#7"]}
    assert "pending_steps" not in values(api, DECIDED) | values(api, LATER)


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("verb", "status", "state"),
    [
        ("amend", "active", "open"),
        ("supersede", "superseded", "closed"),
        ("withdraw", "revoked", "closed"),
        ("expire", "deprecated", "closed"),
    ],
)
def test_amend_keeps_the_ruling_active_and_ends_keep_the_reason(
    verb: str, status: str, state: str
) -> None:
    api = pair()
    cw.change_decision(change(verb), client=api)
    old = values(api, DECIDED)
    assert (old["status"], api.issues[DECIDED.path]["state"]) == (status, state)
    assert ("ended" in old) is (verb != "amend")
    assert "Effective 2026-12-01. Reason: clearer" in str(api.comments[0]["body"])
    expected_status = (
        "In review"
        if state != "closed"
        else ("Done" if verb == "supersede" else "Not planned")
    )
    assert api.native.status == expected_status
    assert bool(api.native.status_writes) == (state == "closed")


@pytest.mark.usefixtures("private_issue_scans")
def test_decision_changes_write_with_the_requests_app(mocker: MockerFixture) -> None:
    issues = {DECIDED.path: record(), ELSEWHERE.path: record()}
    api = DecisionClient(issues, {"demo": "public", "other": "public"})

    def rest(
        _self: object, method: str, path: str, payload: Json | None = None
    ) -> Json:
        return api.rest(method, path, payload)

    def graphql(_self: object, query: str, variables: Json) -> Json:
        return api.graphql(query, variables)

    configure = mocker.patch.object(cw.GitHubClient, "configure", autospec=True)
    mocker.patch.object(cw.GitHubClient, "rest", autospec=True, side_effect=rest)
    mocker.patch.object(cw.GitHubClient, "graphql", autospec=True, side_effect=graphql)
    mocker.patch.object(cw.secret_scan, "scan", autospec=True)
    cw.change_decision(change(successor=ELSEWHERE))
    assert [(c.args[1], c.kwargs) for c in configure.call_args_list] == [
        ("example/demo", {"projects": False, "app": "requests"}),
        ("example/other", {"projects": False, "app": "requests"}),
    ]
    assert values(api, ELSEWHERE)["links"] == {"supersedes": ["issue:example/demo#7"]}


def _mid_change(verb: str, status: str, pending: list[str] | None) -> Json:
    ended = {"kind": verb, "reason": "clearer", "effective": "2026-12-01"}
    if pending is None:
        return record(status, ended=ended)
    return record(status, ended=ended, pending_steps=pending)


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(
    ("verb", "status", "reason"),
    [
        ("withdraw", "revoked", "not_planned"),
        ("expire", "deprecated", "not_planned"),
        ("supersede", "superseded", "completed"),
    ],
)
def test_resume_after_a_lost_first_write_completes(
    verb: str, status: str, reason: str
) -> None:
    api = pair()
    api.issues[DECIDED.path] = _mid_change(verb, status, ["req-1"])
    cw.change_decision(change(verb), client=api)
    old = values(api, DECIDED)
    assert (old["status"], "pending_steps" in old) == (status, False)
    assert api.issues[DECIDED.path]["state_reason"] == reason
    assert api.issues[DECIDED.path]["state"] == "closed"
    assert len(api.comments) == 1
    if verb == "supersede":
        assert old["links"] == {"superseded_by": ["issue:example/demo#9"]}
        assert values(api, LATER)["links"] == {"supersedes": ["issue:example/demo#7"]}
        assert "pending_steps" not in values(api, LATER)


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize("pending", [["other-request"], None])
@pytest.mark.parametrize("verb", ["withdraw", "expire", "supersede"])
def test_an_ended_ruling_from_another_request_is_still_refused(
    verb: str, pending: list[str] | None
) -> None:
    api = pair()
    status = {"withdraw": "revoked", "expire": "deprecated"}.get(verb, "superseded")
    api.issues[DECIDED.path] = _mid_change(verb, status, pending)
    with pytest.raises(cw.Refused, match="not an active"):
        cw.change_decision(change(verb), client=api)
    assert api.writes == []


_CANONICAL = f"N:{LATER.path}"


class _FaultClient(DecisionClient):
    def __init__(self, status: str, state: str, canonical: str | None = None) -> None:
        super().__init__({DECIDED.path: record(), LATER.path: record()})
        self.native.status = self.old = status
        self.state, self.canonical = state, canonical
        self.unmarked = False
        self.applied = 0
        self.fault: tuple[object, str] | None = None

    def _write(self, apply: Callable[[], Json]) -> Json:
        index = self.applied
        if self.fault == (index, "before"):
            raise OSError(index)
        reply = apply()
        self.applied += 1
        if self.fault == (index, "lost"):
            raise OSError(index)
        return reply

    @override
    def rest(self, method: str, path: str, payload: Json | None = None) -> Json:
        rest = super().rest
        if method == "GET":
            return rest(method, path, payload)
        return self._write(lambda: rest(method, path, payload))

    def _duplicate_write(self, query: str) -> Json:
        if "closeIssue(" in query:
            self.state, self.canonical = "CLOSED", _CANONICAL
        elif "reopenIssue(" in query:
            self.state = "OPEN"
        else:
            self.unmarked = True
        return {
            "data": {"unmarkIssueAsDuplicate": {"duplicate": {"state": self.state}}}
        }

    @override
    def graphql(self, query: str, variables: Json) -> Json:
        if "timelineItems(" in query:
            return duplicate_reply(self.state, self.canonical, unmarked=self.unmarked)
        if "input" in variables:
            return self._write(lambda: self._duplicate_write(query))
        if "setIssueStatus(" in query:
            return self._write(lambda: self.native.graphql(query, variables))
        read = "projectItems(" if "projectItems(" in query else "issue(number"
        if self.native.status_writes and self.fault and self.fault[0] == read:
            if self.fault[1] == "error":
                raise RuntimeError(read)
            return cast("Json", status_reply(query, self.old))
        return self.native.graphql(query, variables)


def _assert_finished(api: _FaultClient) -> None:
    receipt = IssueJournal().receipt("req-1")
    assert receipt is not None
    assert receipt.pending_steps == ()
    assert "pending_steps" not in values(api, DECIDED) | values(api, LATER)


def _assert_pending(api: _FaultClient, verb: str, writes: int, journal: Path) -> None:
    if not verb:
        assert list(journal.glob("*.pending"))
        return
    receipt = IssueJournal().receipt("req-1")
    assert receipt is not None
    assert receipt.pending_steps
    refs = (LATER, DECIDED) if verb == "supersede" else (DECIDED,)
    for offset, ref in enumerate(refs):
        if offset < api.applied <= writes - len(refs):
            assert values(api, ref)["pending_steps"] == ["req-1"]


def _fault_scenarios() -> list[tuple[tuple[str, bool, str, int], tuple[object, str]]]:
    cases = [
        ("withdraw", False, "OPEN", 5),
        ("supersede", False, "OPEN", 7),
        ("", False, "OPEN", 2),
        ("", True, "CLOSED", 3),
        ("", True, "OPEN", 2),
    ]
    return [
        (case, fault)
        for case in cases
        for fault in [
            *((i, mode) for i in range(case[3]) for mode in ("before", "lost")),
            *(
                (read, mode)
                for read in ("issue(number", "projectItems(")
                for mode in ("stale", "error")
            ),
        ]
    ]


@pytest.mark.usefixtures("private_issue_scans")
@pytest.mark.parametrize(("case", "fault"), _fault_scenarios())
def test_fault_injection_preserves_markers_and_resumes(
    case: tuple[str, bool, str, int],
    fault: tuple[object, str],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    verb, remove, state, writes = case
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path))
    api = _FaultClient(
        "Done" if remove else "In review", state, _CANONICAL if remove else None
    )
    api.fault = fault

    def run() -> None:
        if verb:
            cw.change_decision(change(verb), client=api)
        else:
            link_edges.write_duplicate(api, DECIDED, LATER, remove=remove)

    with pytest.raises((OSError, RuntimeError)):
        run()
    _assert_pending(api, verb, writes, tmp_path)
    api.fault = None
    run()
    expected_status = (
        "Backlog"
        if remove
        else ("Not planned" if verb in {"withdraw", "expire"} else "Done")
    )
    assert (api.native.status, api.applied) == (expected_status, writes)
    assert not list(tmp_path.glob("*.pending"))
    if verb:
        _assert_finished(api)


@pytest.mark.usefixtures("private_issue_scans")
def test_legacy_decision_receipt_closes_and_verifies_done() -> None:
    asked, journal = change(), IssueJournal()
    ruling = DECIDED.issue_id
    inputs: Json = {"issue": ruling, "input": {"change": repr(asked)}, "origin": None}
    digest = request_digest(asked.verb, inputs)
    linked = ("link_successor", "link_ruling", "note")
    with journal.request("req-1"):
        receipt = journal.reserve(
            digest, (*linked, "finish_successor", "finish_ruling"), ruling
        )
    for step in linked:
        receipt = journal.advance(receipt, step, ruling)
    api = _FaultClient("In review", "OPEN")
    api.issues[DECIDED.path] = _mid_change("supersede", "superseded", ["req-1"])
    api.issues[LATER.path] = record(pending_steps=["req-1"])
    api.fault = ("projectItems(", "stale")
    with pytest.raises(RuntimeError, match="Work project Status"):
        cw.change_decision(asked, client=api)
    markers = [values(api, r)["pending_steps"] for r in (DECIDED, LATER)]
    assert markers == [["req-1"], ["req-1"]]
    api.fault = None
    cw.change_decision(asked, client=api)
    _assert_finished(api)
    assert (api.native.status, api.applied) == ("Done", 4)
