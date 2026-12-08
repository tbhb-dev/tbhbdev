from dataclasses import dataclass, field
from datetime import date
from typing import cast
lazy from pathlib import Path

import pytest

from tbhbdev.content import issue_decision_validity as dv

Json = dv.Json
RULING = dv.IssueRef("example", "demo", 7)
NEWER = dv.IssueRef("example", "demo", 9)
OTHER = dv.IssueRef("example", "other", 3)
DAY = date(2026, 12, 1)


def record(status: str = "active", by: str = "tbhb", **extra: object) -> dv.Json:
    values: dv.Json = {
        "status": status,
        "decided_by": by,
        "dates": {"decided": "2026-11-01"},
    }
    return {
        "state": "open",
        "body": dv.render_issue_body("# Ruling", values | extra),
    }


@dataclass
class Fake:
    issues: dict[str, dv.Json]
    visibility: dict[str, str] = field(
        default_factory=lambda: {"demo": "private", "other": "private"}
    )
    comments: list[dv.Json] = field(default_factory=list)
    writes: list[tuple[str, str]] = field(default_factory=list)
    fail_on: int | None = None

    def rest(self, method: str, path: str, payload: dv.Json | None = None) -> dv.Json:
        repo = path.split("/")[3]
        if path.count("/") == 3:
            return {"visibility": self.visibility[repo], "full_name": f"example/{repo}"}
        if method == "GET" and "/comments" in path:
            return cast("dv.Json", list(self.comments))
        if method == "GET":
            return self.issues[path]
        if self.fail_on == len(self.writes):
            msg = "interrupted"
            raise OSError(msg)
        self.writes.append((method, path))
        if method == "POST":
            self.comments.append({"id": len(self.comments) + 1, **(payload or {})})
            return self.comments[-1]
        self.issues[path] |= payload or {}
        return {}

    def graphql(self, query: str, variables: dv.Json) -> dv.Json:
        raise AssertionError(query, variables)


def values(api: Fake, ref: dv.IssueRef) -> dv.Json:
    return cast("dv.Json", dv.split_issue_record(str(api.issues[ref.path]["body"]))[1])


def change(verb: str = "supersede", **over: object) -> dv.Change:
    fields = {
        "verb": verb,
        "ruling": RULING,
        "successor": None if verb in {"withdraw", "expire"} else NEWER,
        "effective": DAY,
        "reason": "clearer",
        "request_id": "req-1",
    }
    return dv.Change(**(fields | over))  # type: ignore[arg-type]


def run(api: Fake, request: dv.Change, *, dry_run: bool = False) -> dv.Json:
    apis = {"example/demo": api, "example/other": api}
    return dv.change_decision(
        request, apis, (lambda *_a, **_k: None, "test"), dry_run=dry_run
    )


@pytest.fixture(autouse=True)
def private_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))


def pair(**newer: object) -> Fake:
    return Fake({RULING.path: record(), NEWER.path: record(by="tbhb", **newer)})


@pytest.mark.parametrize(
    ("message", "build", "asked"),
    [
        ("itself", pair, change(successor=RULING)),
        (
            "not an active",
            lambda: Fake({RULING.path: record("revoked"), NEWER.path: record()}),
            change(),
        ),
        (
            "cycle",
            lambda: pair(links={"supersedes": ["issue:example/demo#7"]}),
            change(),
        ),
        (
            "operator",
            lambda: Fake({RULING.path: record(), NEWER.path: record(by="agent")}),
            change(),
        ),
        ("precedes", pair, change(effective=date(2026, 10, 1))),
        (
            "private",
            lambda: Fake(
                {RULING.path: record(), OTHER.path: record()},
                {"demo": "private", "other": "public"},
            ),
            change(successor=OTHER),
        ),
    ],
)
def test_refusals_write_nothing(
    message: str, build: type[Fake], asked: dv.Change
) -> None:
    api = build()
    with pytest.raises(dv.Refused, match=message):
        run(api, asked)
    assert api.writes == []


def test_supersede_links_both_ways_and_ends_the_ruling() -> None:
    api = pair()
    run(api, change())
    old, new = values(api, RULING), values(api, NEWER)
    assert new["links"] == {"supersedes": ["issue:example/demo#7"]}
    assert old["links"] == {"superseded_by": ["issue:example/demo#9"]}
    assert (old["status"], old["ended"]["reason"]) == ("superseded", "clearer")
    assert old["ended"]["effective"] == old["dates"]["closed"] == "2026-12-01"
    assert "pending_steps" not in old | new
    assert api.issues[RULING.path]["state"] == "closed"
    assert len(api.comments) == 1


def test_interrupted_request_resumes_with_one_note() -> None:
    api = pair()
    api.fail_on = 1
    with pytest.raises(OSError, match="interrupted"):
        run(api, change())
    assert values(api, NEWER)["pending_steps"]
    api.fail_on = None
    run(api, change())
    run(api, change())
    assert len(api.comments) == 1
    assert values(api, RULING)["links"] == {"superseded_by": ["issue:example/demo#9"]}
    assert values(api, NEWER)["links"] == {"supersedes": ["issue:example/demo#7"]}
    assert len(api.writes) == 5


def test_note_lost_after_post_is_found_by_its_marker() -> None:
    api = pair()
    run(api, change(), dry_run=True)
    assert api.writes == []
    api.comments.append({"id": 5, "body": dv._note(change())})  # noqa: SLF001
    run(api, change())
    assert len(api.comments) == 1


def test_amend_keeps_the_ruling_active() -> None:
    api = pair()
    run(api, change("amend"))
    assert values(api, RULING)["links"] == {"amended_by": ["issue:example/demo#9"]}
    assert (values(api, RULING)["status"], api.issues[RULING.path]["state"]) == (
        "active",
        "open",
    )


@pytest.mark.parametrize(
    ("verb", "status"), [("withdraw", "revoked"), ("expire", "deprecated")]
)
def test_withdraw_and_expire_keep_reason_and_date(verb: str, status: str) -> None:
    api = pair()
    run(api, change(verb))
    old = values(api, RULING)
    assert (old["status"], old["ended"]) == (
        status,
        {"kind": verb, "reason": "clearer", "effective": "2026-12-01"},
    )
    assert api.issues[RULING.path]["state"] == "closed"
    assert "2026-12-01" in str(api.comments[0]["body"])
