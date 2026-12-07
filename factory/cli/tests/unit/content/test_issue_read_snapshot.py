import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import cast

import pytest

from tbhbdev.content import issue_read_snapshot


@pytest.fixture
def decision_snapshot(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fixture = Path(__file__).with_name("testdata") / "decision_reads.json"
    data = json.loads(fixture.read_text(encoding="utf-8"))
    repo = data["row"]["repo"]

    def ruling(number: int, title: str, **changes: object) -> tuple[str, str]:
        record = data["record"] | {"id": f"decision:{number}"} | changes
        address = f"{repo}#{number}"
        body = json.dumps({"version": 1, "values": record})
        row = data["row"] | {
            "address": address,
            "title": title,
            "body": f"Ruling text.\n\n```json tbhbdev-record\n{body}\n```\n",
        }
        return address, json.dumps(row)

    path = tmp_path / "snapshot.db"
    monkeypatch.setenv("TBHBDEV_ISSUE_SNAPSHOT", str(path))
    monkeypatch.delenv("TBHBDEV_SNAPSHOT_CREDENTIAL", raising=False)
    store = issue_read_snapshot.snapshot_store([repo])
    cases = [ruling(n, title, **changes) for n, title, changes in data["cases"]]
    cases.append((f"{repo}#7", json.dumps({"address": f"{repo}#7", "repo": repo})))
    cases.extend(ruling(n, "Ceiling") for n in range(10, 22))
    with closing(sqlite3.connect(path)) as conn, conn:
        conn.execute(
            "INSERT INTO snapshot_meta VALUES (1, ?, 'default', ?, ?)",
            (store.scope.key, json.dumps([repo]), "2026-01-01T00:00:00+00:00"),
        )
        conn.executemany("INSERT INTO snapshot_rows VALUES ('issue', ?, ?)", cases)


def _read_decisions(
    capsys: pytest.CaptureFixture[str], *args: str
) -> dict[str, object]:
    argv = [*args, "--repo", "example/demo", "--json"]
    assert issue_read_snapshot.main(argv, "issue") == 0
    output = capsys.readouterr().out
    assert "decision:hidden" not in output
    return cast("dict[str, object]", json.loads(output))


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(
    ("at", "valid", "extra"),
    [
        ("2026-05-01", "1", set()),
        ("2026-07-01", "2", {"3"}),
    ],
)
def test_decision_precedent(
    at: str, valid: str, extra: set[str], capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _read_decisions(
        capsys, "precedent", "runtime", "--at", at, "--scope", "build"
    )
    rows = cast("list[dict[str, str]]", payload["decisions"])
    matches = {row["id"].removeprefix("decision:"): row for row in rows}
    assert set(matches) == {valid, "4", "5", "8", "9"} | extra
    assert matches[valid]["validity"] == "valid"
    assert matches[valid]["authority"] == "operator"
    assert all(matches[n]["authority"] == "unknown" for n in ("4", "5", "8", "9"))


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(
    "terms",
    [
        ("show", "decision:1"),
        ("view", "example/demo#1"),
        ("search", "runtime ruling"),
        ("list",),
    ],
)
def test_decision_read(
    terms: tuple[str, ...], capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _read_decisions(capsys, *terms, "--at", "2026-07-01", "--history")
    assert cast("float", payload["index_age_seconds"]) >= 0
    rows = cast("list[dict[str, object]]", payload["decisions"])
    row = next(row for row in rows if row["id"] == "decision:1")
    assert row["state"] == "closed"
    assert row["validity"] == "superseded"
    assert row["duty"] == "Operator"
    assert row["basis"] == ["issue:example/demo#7"]
    assert row["links"] == {"superseded_by": ["decision:2"]}
    assert row["history"] == [{"body": "Recorded a correction."}]


@pytest.mark.usefixtures("decision_snapshot")
@pytest.mark.parametrize(("query", "count"), [("ceiling", 10), ("unmatched", 0)])
def test_decision_precedent_limit_and_empty(
    query: str, count: int, capsys: pytest.CaptureFixture[str]
) -> None:
    payload = _read_decisions(capsys, "precedent", query)
    assert len(cast("list[object]", payload["decisions"])) == count
    assert payload["result"] == ("matches" if count else "no matches")
