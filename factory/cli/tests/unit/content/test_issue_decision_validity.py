from dataclasses import dataclass, field
from datetime import date
from typing import cast
lazy from collections.abc import Callable
lazy from pathlib import Path

import pytest

from tbhbdev.content import issue_decision_validity as dv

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
            return cast("dv.Json", cast("object", list(self.comments)))
        if method == "GET":
            return self.issues[path]
        self.writes.append((method, path))
        if method == "POST":
            self.comments.append({"id": len(self.comments) + 1, **(payload or {})})
        else:
            self.issues[path] |= payload or {}
        if self.fail_on == len(self.writes) - 1:
            msg = "interrupted"
            raise OSError(msg)
        return self.comments[-1] if method == "POST" else {}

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


def run(api: Fake, request: dv.Change) -> dv.Json:
    apis = {"example/demo": api, "example/other": api}
    return dv.change_decision(request, apis, (lambda *_a, **_k: None, "test"))


@pytest.fixture(autouse=True)
def private_state(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("TBHBDEV_ISSUE_JOURNAL", str(tmp_path / "journal"))
    monkeypatch.setenv("TBHBDEV_AUDIT_LOG", str(tmp_path / "audit.jsonl"))


def pair() -> Fake:
    return Fake({RULING.path: record(), NEWER.path: record()})


@pytest.mark.parametrize(
    ("message", "build", "asked"),
    [
        ("replace itself", pair, change(successor=RULING)),
        (
            "not an active",
            lambda: Fake({RULING.path: record("revoked"), NEWER.path: record()}),
            change(),
        ),
        (
            "cycle",
            lambda: Fake(
                {
                    RULING.path: record(links={"amends": ["issue:example/demo#9"]}),
                    NEWER.path: record(),
                }
            ),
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
    message: str, build: Callable[[], Fake], asked: dv.Change
) -> None:
    api = build()
    with pytest.raises(dv.Refused, match=message):
        run(api, asked)
    assert api.writes == []


@pytest.mark.parametrize("lost", [0, 2])
def test_interrupted_request_resumes_with_one_note(lost: int) -> None:
    api = pair()
    api.fail_on = lost
    with pytest.raises(OSError, match="interrupted"):
        run(api, change())
    assert values(api, NEWER)["pending_steps"]
    api.fail_on = None
    run(api, change())
    run(api, change())
    assert len(api.comments) == 1
    assert values(api, RULING)["links"] == {"superseded_by": ["issue:example/demo#9"]}
    assert values(api, NEWER)["links"] == {"supersedes": ["issue:example/demo#7"]}
    assert "pending_steps" not in values(api, RULING) | values(api, NEWER)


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
    run(api, change(verb))
    old = values(api, RULING)
    assert (old["status"], api.issues[RULING.path]["state"]) == (status, state)
    assert ("ended" in old) is (verb != "amend")
    assert "Effective 2026-12-01. Reason: clearer" in str(api.comments[0]["body"])
