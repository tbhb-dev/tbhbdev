import json
lazy from pathlib import Path

import pytest

from tbhbdev.self_improve import command

NOW = "2026-12-01T00:00:00Z"
LATER = "2026-12-02T00:00:00Z"
# A recorded pass input: one signal over its threshold, one under it.
SIGNALS = [
    {"trigger": "repeated-failure", "subject": "lint", "count": 4},
    {"trigger": "slow-check", "subject": "tests", "count": 1},
]
OPENED = {
    "id": "repeated-failure-lint",
    "trigger": "repeated-failure",
    "subject": "lint",
    "state": "candidate",
    "opened_at": NOW,
    "updated_at": NOW,
    "evidence": 4,
}


class Loki:
    def __init__(self) -> None:
        self.lines: list[dict[str, str]] = []

    def send(self, _url: str, line: dict[str, str]) -> None:
        self.lines.append(line)


@pytest.fixture
def loki(monkeypatch: pytest.MonkeyPatch) -> Loki:
    fake = Loki()
    monkeypatch.setenv("TBHBDEV_LOKI_URL", "http://loki.invalid")
    monkeypatch.setattr(command, "send", fake.send)
    monkeypatch.setattr(command, "now", lambda: NOW)
    return fake


@pytest.fixture
def signals(tmp_path: Path) -> Path:
    path = tmp_path / "signals.json"
    path.write_text(json.dumps(SIGNALS))
    return path


def run(signals: Path, tmp_path: Path, *flags: str) -> int:
    return command.main(
        [
            "loop",
            "self-improve",
            *flags,
            "--signals",
            str(signals),
            "--records",
            str(tmp_path / "records"),
        ]
    )


def written(tmp_path: Path) -> dict[str, command.records.Record]:
    return {
        path.name: json.loads(path.read_text())
        for path in sorted((tmp_path / "records").glob("*.json"))
    }


def test_pass_opens_a_candidate_and_sends_its_event(
    loki: Loki, signals: Path, tmp_path: Path
) -> None:
    assert run(signals, tmp_path, "--once") == 0
    assert written(tmp_path) == {"repeated-failure-lint.json": OPENED}
    assert loki.lines == [
        {
            "id": "repeated-failure-lint",
            "trigger": "repeated-failure",
            "subject": "lint",
            "from": "none",
            "to": "candidate",
        }
    ]


def test_second_pass_changes_nothing(loki: Loki, signals: Path, tmp_path: Path) -> None:
    run(signals, tmp_path)
    loki.lines.clear()
    assert run(signals, tmp_path) == 0
    assert loki.lines == []
    assert written(tmp_path) == {"repeated-failure-lint.json": OPENED}


def test_cleared_signal_withdraws_the_candidate(
    loki: Loki, signals: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(signals, tmp_path)
    loki.lines.clear()
    signals.write_text("[]")
    monkeypatch.setattr(command, "now", lambda: LATER)
    assert run(signals, tmp_path) == 0
    assert written(tmp_path)["repeated-failure-lint.json"] == {
        **OPENED,
        "state": "withdrawn",
        "updated_at": LATER,
    }
    assert [(line["from"], line["to"]) for line in loki.lines] == [
        ("candidate", "withdrawn")
    ]


def test_returning_signal_reopens_a_withdrawn_candidate(
    loki: Loki, signals: Path, tmp_path: Path
) -> None:
    run(signals, tmp_path)
    original = signals.read_text()
    signals.write_text("[]")
    run(signals, tmp_path)
    signals.write_text(original)
    loki.lines.clear()
    assert run(signals, tmp_path) == 0
    assert [(line["from"], line["to"]) for line in loki.lines] == [
        ("withdrawn", "candidate")
    ]
    assert written(tmp_path)["repeated-failure-lint.json"]["state"] == "candidate"


def test_dry_run_prints_moves_and_writes_nothing(
    loki: Loki, signals: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert run(signals, tmp_path, "--dry-run") == 0
    assert capsys.readouterr().out.splitlines() == [
        "repeated-failure-lint none -> candidate"
    ]
    assert not (tmp_path / "records").exists()
    assert loki.lines == []


def test_check_exits_one_while_a_move_is_pending(
    loki: Loki, signals: Path, tmp_path: Path
) -> None:
    assert run(signals, tmp_path, "--check") == 1
    assert not (tmp_path / "records").exists()
    assert loki.lines == []
    run(signals, tmp_path)
    assert run(signals, tmp_path, "--check") == 0


def test_dry_run_and_check_need_no_loki_url(
    signals: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TBHBDEV_LOKI_URL", raising=False)
    assert run(signals, tmp_path, "--dry-run") == 0
    assert run(signals, tmp_path, "--check") == 1


def test_missing_loki_url_fails_before_any_write(
    signals: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("TBHBDEV_LOKI_URL", raising=False)
    assert run(signals, tmp_path) == command.EXIT_UNREADABLE
    assert not (tmp_path / "records").exists()


@pytest.mark.usefixtures("loki")
def test_failed_send_keeps_the_record_unwritten(
    signals: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(_url: str, _line: dict[str, str]) -> None:
        raise OSError

    monkeypatch.setattr(command, "send", refuse)
    assert run(signals, tmp_path) == command.EXIT_UNREADABLE
    assert written(tmp_path) == {}


@pytest.mark.usefixtures("loki")
def test_unknown_trigger_in_signals_is_unreadable(
    signals: Path, tmp_path: Path
) -> None:
    signals.write_text(json.dumps([{"trigger": "vibes", "subject": "x", "count": 9}]))
    assert run(signals, tmp_path) == command.EXIT_UNREADABLE


@pytest.mark.usefixtures("loki")
def test_unreadable_signals_file(tmp_path: Path) -> None:
    assert run(tmp_path / "missing.json", tmp_path) == command.EXIT_UNREADABLE


def test_usage_error(capsys: pytest.CaptureFixture[str]) -> None:
    assert command.main(["loop", "self-improve", "--bogus"]) == command.EXIT_USAGE
    assert "usage: tbhbdev factory loop self-improve" in capsys.readouterr().err


def test_send_posts_one_stream_entry_with_a_timeout(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[str, object, object]] = []

    class Response:
        def raise_for_status(self) -> None:
            return None

    def post(url: str, *, json: object, timeout: object) -> Response:
        calls.append((url, json, timeout))
        return Response()

    monkeypatch.setattr(command.httpx2, "post", post)
    monkeypatch.setattr(command.time, "time_ns", lambda: 42)
    command.send("http://loki.invalid", {"to": "candidate"})
    assert calls == [
        (
            "http://loki.invalid/loki/api/v1/push",
            {
                "streams": [
                    {
                        "stream": {"job": "self-improve"},
                        "values": [["42", '{"to": "candidate"}']],
                    }
                ]
            },
            command.TIMEOUT,
        )
    ]
