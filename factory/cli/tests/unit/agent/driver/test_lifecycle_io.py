"""Exercise coordinator lifecycle through fake tools and run records."""

import dataclasses
import json
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING

import pytest

from tbhbdev.agent import lifecycle, metadata, model, transport
from tbhbdev.agent.decisions.remote import remote_run
from tbhbdev.agent.driver.decisions import output
from tbhbdev.agent.launch.decisions.metadata import Outcome, TerminalReceipt
from tbhbdev.support import polling, ssh
from tbhbdev.testing.builders.agent import AFAKT
from tbhbdev.testing.builders.driver_scenarios import CONFIG, kept, set_clock, ticking
from tbhbdev.testing.fixtures.agent_cli_example import command, launch

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.testing.builders.agent_driver import Remote


@pytest.mark.parametrize("verb", ["status", "wait", "unreachable", "finished"])
def test_unsandboxed_run_is_visible(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    verb: str,
) -> None:
    if verb == "finished":
        remote.configure(launch={"exit_code": "0"})
    assert launch(remote, "--account", "ops", "--unsandboxed", "o/r#1") == 0
    suffix = " sandbox=none authorized_by=o/r#1"
    assert suffix in capsys.readouterr().out
    if verb == "finished":
        return
    if verb == "wait":
        remote.file(".exit_code", "0")
        remote.configure(session=False)
    if verb == "unreachable":
        remote.configure(ssh=[{"rc": 255}] * 10)
        ticking(monkeypatch, 240)
    assert command("wait" if verb == "unreachable" else verb) == (
        75 if verb == "unreachable" else 0
    )
    assert suffix in capsys.readouterr().out


@pytest.mark.parametrize("final", [True, False])
def test_wait_success(
    remote: Remote, capsys: pytest.CaptureFixture[str], final: bool
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.file(".exit_code", "4\n")
    remote.file(".out", "stream answer\n")
    if final:
        remote.file(".out.final", "final answer\n")
    expected = kept()
    assert command("wait") == 4
    assert capsys.readouterr() == (
        "sample: exit_code=4\n"
        + ("final answer\n" if final else "stream answer\n")
        + "\n"
        + output.INSPECTION_WARNING
        + "\n"
        + expected,
        "",
    )


@pytest.mark.parametrize("rc", [0, 4])
def test_wait_finished_scratch_run(
    remote: Remote, capsys: pytest.CaptureFixture[str], rc: int
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    run = metadata.load(CONFIG, "sample")
    run.request = dataclasses.replace(
        run.request, repo="", profile=model.Profile.SCRATCH
    )
    remote.configure(session=False)
    remote.file(".phase", "finished\n")
    remote.file(".exit_code", f"{rc}\n")
    remote.file(".out.final", "scratch answer\n")

    assert lifecycle.wait(CONFIG, run) == rc
    assert capsys.readouterr() == (
        f"sample: exit_code={rc}\nscratch answer\n\n"
        + output.INSPECTION_WARNING
        + "\n",
        "",
    )


def test_wait_finished_repository_run_keeps_worktree(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(session=False)
    remote.file(".phase", "finished\n")
    remote.file(".exit_code", "0\n")

    assert command("wait") == 0
    assert capsys.readouterr().out.endswith(kept())


def test_wait_unreachable(
    remote: Remote, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(ssh=[{"rc": 255}] * 4)
    ticking(monkeypatch)
    assert command("wait") == 75
    assert capsys.readouterr() == (
        "sample: exit_code=unreachable\n" + output.INSPECTION_WARNING + "\n",
        "",
    )


def test_wait_unknown(remote: Remote, capsys: pytest.CaptureFixture[str]) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(session=False)
    expected = kept()
    assert command("wait") == 1
    assert capsys.readouterr() == (
        "sample: exit_code=unknown\n\n" + output.INSPECTION_WARNING + "\n" + expected,
        "",
    )


@pytest.mark.parametrize(
    ("session", "rc", "expected"),
    [
        (True, None, "running"),
        (False, "0\n", "0"),
        (False, "7\n", "7"),
        (False, None, "unknown"),
    ],
)
def test_status(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    session: bool,
    rc: str | None,
    expected: str,
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(session=session)
    remote.file(".phase", "running\n")
    if rc is not None:
        remote.file(".exit_code", rc)
    before = len(remote.records("ssh"))
    assert command("status") == 0
    assert len(remote.records("ssh")) == before + 1
    output = capsys.readouterr()
    assert output.err == ""
    started = json.loads(metadata.metadata_path("sample").read_text())["started"]
    assert output.out == (
        f"sample: phase=running exit_code={expected} host=example-linux "
        f"account=agent started={started} launcher=tools\n"
    )


def test_status_reports_a_run_whose_host_lost_its_process_as_dead(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    path = metadata.metadata_path("sample")
    record = json.loads(path.read_text())
    started = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    path.write_text(json.dumps({**record, "started": started}))
    remote.configure(session=False)
    assert command("status") == 0
    assert capsys.readouterr().out == (
        f"sample: phase=dead exit_code=137 host=example-linux "
        f"account=agent started={started} launcher=tools\n"
    )


def test_status_reports_an_unreachable_host_with_the_local_record(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    mocker: MockerFixture,
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()

    def unreachable(*_args: object, **_kwargs: object) -> transport.Reading:
        message = "example-linux: transport failed"
        raise ssh.TransportError(message)

    mocker.patch.object(transport, "read", autospec=True, side_effect=unreachable)
    assert command("status") == 1
    output = capsys.readouterr()
    started = json.loads(metadata.metadata_path("sample").read_text())["started"]
    assert output.err == ""
    assert output.out == (
        f"sample: phase=unknown exit_code=unknown host=example-linux "
        f"account=agent started={started} launcher=tools"
        " host unreachable, run state unknown\n"
    )


@pytest.mark.parametrize(
    ("rc", "reason"),
    [
        (4, "push failed: rejected"),
        (4, "push refused: the draft is committed"),
        (5, "pr not opened: no draft"),
        (4, "commit check failed: cannot check new commits (TimeoutExpired)"),
        (6, "no new commit: the build required one (--expect-commit)"),
        (9, "push failed: no new tip for agent/sample on origin"),
        (10, "review not posted: the pull request head moved since the run judged it"),
    ],
)
def test_status_shows_the_last_publication_reason(
    remote: Remote, capsys: pytest.CaptureFixture[str], rc: int, reason: str
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.file(".phase", "finished\n")
    remote.file(".exit_code", f"{rc}\n")
    remote.file(
        ".log",
        "ordinary log text\n" * 4200 + f"push skipped: earlier\n{reason}\ncleanup\n",
    )
    assert command("status") == 0
    output = capsys.readouterr().out
    assert output.startswith(f"sample: phase=finished exit_code={rc} ({reason}) ")
    assert "earlier" not in output
    assert "cleanup" not in output


@pytest.mark.parametrize(
    ("written", "expected"),
    [
        (
            {".branch": "agent/sample", ".pr": "none", ".publication": "published"},
            {"branch": "agent/sample", "pr": "none", "publication": "published"},
        ),
        ({".pr": "unknown"}, {"branch": None, "pr": "unknown", "publication": None}),
    ],
    ids=["no-pr", "failed-lookup"],
)
def test_status_json_reports_the_end_fields(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    written: dict[str, str],
    expected: dict[str, str | None],
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.file(".phase", "ended\n")
    remote.file(".exit_code", "11\n")
    remote.file(".exit_producer", "harness\n")
    for suffix, text in written.items():
        remote.file(suffix, text + "\n")
    before = len(remote.records("ssh"))
    assert command("status", "--json") == 0
    assert len(remote.records("ssh")) == before + 1
    assert json.loads(capsys.readouterr().out) == {
        "run": "sample",
        "phase": "ended",
        "exit_code": "11",
        "exit_producer": "harness",
        **expected,
    }


def test_status_json_reads_a_long_publication_result(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    result = "kept local: could not publish the run branch: " + "x" * 250
    assert launch(remote) == 0
    capsys.readouterr()
    remote.file(".phase", "ended\n")
    remote.file(".exit_code", "9\n")
    remote.file(".publication", result + "\n")
    assert command("status", "--json") == 0
    assert json.loads(capsys.readouterr().out)["publication"] == result


def test_status_json_of_an_unreachable_host_has_empty_fields(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(ssh=[{"rc": 255}])
    assert command("status", "--json") == 1
    assert json.loads(capsys.readouterr().out) == {
        "run": "sample",
        "phase": "unknown",
        "exit_code": "unknown",
        **dict.fromkeys(("branch", "pr", "publication", "exit_producer")),
    }


def test_kill_host_rc(remote: Remote) -> None:
    assert launch(remote) == 0
    remote.configure(kill_rc="143\n")
    assert command("kill") == 0
    assert (remote.state / "sample.exit_code").read_text() == "143\n"
    assert not (remote.state / "sample.exit_code.pending").exists()
    assert not any(
        ".exit_code.fallback" in str(record["args"]) for record in remote.records("ssh")
    )


@pytest.mark.parametrize("sent", [False, True])
@pytest.mark.parametrize("kill_rc", ["143\n", None])
def test_kill_says_whether_a_review_may_be_posted(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    kill_rc: str | None,
    *,
    sent: bool,
) -> None:
    assert launch(remote) == 0
    remote.configure(kill_rc=kill_rc)
    if sent:
        remote.file(".review.sent", "")
    capsys.readouterr()
    assert command("kill") == 0
    line = "sample: the review may already be posted, look at the pull request\n"
    assert capsys.readouterr().out == (line if sent else "")
    assert (remote.state / "sample.stop").stat().st_mode & 0o777 == 0o600


@pytest.mark.parametrize("sent", [False, True])
@pytest.mark.parametrize(
    ("log", "line"),
    [
        ("afakt launch: sent\nafakt launch: last\nother\n", "afakt launch: last\n"),
        ("other\n", ""),
        (None, ""),
    ],
)
def test_kill_shows_the_last_launch_of_a_run_in_afakt(
    remote: Remote,
    capsys: pytest.CaptureFixture[str],
    log: str | None,
    line: str,
    *,
    sent: bool,
) -> None:
    assert launch(remote) == 0
    remote.configure(kill_rc="143\n")
    if log is not None:
        remote.file(".log", log)
    if sent:
        remote.file(".review.sent", "")
    call = transport.call_bytes

    def over_ssh(
        host: model.Host,
        command: tuple[str, ...],
        stdin: transport.Stdin,
        *,
        timeout: float,
    ) -> bytes:
        # REMOTE stands in for a machine behind SSH.
        plain = dataclasses.replace(host, afakt=None)
        return call(plain, command, stdin, timeout=timeout)

    host = dataclasses.replace(CONFIG.hosts[0], afakt=AFAKT)
    config = dataclasses.replace(CONFIG, hosts=(host,))
    capsys.readouterr()
    with pytest.MonkeyPatch.context() as patches:
        patches.setattr(transport, "call_bytes", over_ssh)
        assert lifecycle.kill(config, metadata.load(config, "sample")) == 0
    marker = "sample: the review may already be posted, look at the pull request\n"
    assert capsys.readouterr().out == (marker if sent else "") + line


def test_kill_of_an_ordinary_run_ignores_a_launch_line_in_its_log(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    remote.configure(kill_rc="143\n")
    remote.file(".log", "afakt launch: quoted by the agent\n")
    capsys.readouterr()
    assert command("kill") == 0
    assert capsys.readouterr().out == ""


def test_kill_fallback(remote: Remote, monkeypatch: pytest.MonkeyPatch) -> None:
    assert launch(remote) == 0
    ticking(monkeypatch)
    assert command("kill") == 0
    assert (remote.state / "sample.exit_code").read_text() == "137\n"
    assert (remote.state / "sample.exit_code").stat().st_mode & 0o777 == 0o600


def test_wait_retries_and_resets_failure_time(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(
        ssh=[
            {"rc": 255},
            {"out": "running\n\n1\n1\n"},
            {"rc": 255},
            {"out": "finished\n0\n1\n0\nanswer\n"},
        ]
    )
    ticking(monkeypatch, 40)
    expected = kept()
    assert command("wait") == 0
    assert capsys.readouterr() == (
        "sample: exit_code=0\nanswer\n\n" + output.INSPECTION_WARNING + "\n" + expected,
        "",
    )


def test_kill_refuses_live_session(
    remote: Remote, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    remote.configure(ssh=[{"out": ""}, {"out": "running\n\n1\n1\n"}])
    ticking(monkeypatch)
    assert command("kill") == 1
    assert (
        "session still exists; return code left to run-host" in capsys.readouterr().err
    )
    assert not (remote.state / "sample.exit_code").exists()


def test_kill_waits_for_host_rc(
    remote: Remote, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert launch(remote) == 0
    remote.configure(
        ssh=[None, {"out": "stopping\n\n1\n0\n"}, {"out": "finished\n143\n1\n0\n"}]
    )
    ticking(monkeypatch, 1)
    assert command("kill") == 0
    assert not any(
        ".exit_code.fallback" in str(record["args"]) for record in remote.records("ssh")
    )


def test_wait_poll_and_transport_budget(
    remote: Remote,
    monkeypatch: pytest.MonkeyPatch,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    ticks = iter(range(0, 1000, 110))
    sleeps: list[float] = []
    set_clock(monkeypatch, lambda: next(ticks), sleeps.append)
    readings = iter(
        [
            None,
            transport.Reading("running", None, launched=True, session=True, text=""),
            None,
            transport.Reading(
                "finished", 0, launched=True, session=False, text="answer\n"
            ),
        ]
    )
    timeouts: list[float] = []

    def read(
        config: model.Settings,
        host: model.Host,
        name: tuple[str, str],
        *,
        answer: bool,
        timeout: float,
    ) -> transport.Reading:
        assert config == CONFIG
        assert host == CONFIG.hosts[0]
        assert name == ("sample", metadata.load(CONFIG, "sample").owner)
        assert answer is True
        timeouts.append(timeout)
        reading = next(readings)
        if reading is None:
            message = "example"
            raise ssh.TransportError(message)
        return reading

    mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    expected = kept()
    assert command("wait") == 0
    assert timeouts == [30, 20, 30, 20]
    assert sleeps == [30] * 3
    assert capsys.readouterr() == (
        "sample: exit_code=0\nanswer\n\n" + output.INSPECTION_WARNING + "\n" + expected,
        "",
    )


def test_wait_defaults_and_failure_deadline(
    remote: Remote,
    mocker: MockerFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    ticks = iter([0, 0, 240, 240])
    sleeps: list[float] = []
    clock = {"monotonic": lambda: next(ticks), "sleep": sleeps.append}
    run = metadata.load(CONFIG, "sample")
    timeouts: list[float] = []

    def read(
        _config: model.Settings,
        _host: model.Host,
        _name: tuple[str, str],
        *,
        answer: bool,
        timeout: float,
    ) -> transport.Reading:
        assert answer is True
        timeouts.append(timeout)
        message = "example"
        raise ssh.TransportError(message)

    mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    assert lifecycle.wait(CONFIG, run, **clock) == 75
    assert capsys.readouterr() == (
        "sample: exit_code=unreachable\n" + output.INSPECTION_WARNING + "\n",
        "",
    )
    assert sleeps == [30]
    assert timeouts == [30, 0]


@pytest.mark.parametrize("grace", [10, 80])
def test_kill_grace_and_poll_bounds(
    remote: Remote, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, grace: int
) -> None:
    assert launch(remote) == 0
    config = dataclasses.replace(CONFIG, kill_grace_seconds=grace)
    run = metadata.load(config, "sample")
    ticks = iter([0, 0, grace + 1, grace + 1, grace + 2, grace + 2])
    sleeps: list[float] = []
    set_clock(monkeypatch, lambda: next(ticks), sleeps.append)
    scripts: list[str] = []
    timeouts: list[float] = []

    def shell(
        settings: model.Settings,
        host: model.Host,
        script: str,
        stdin: transport.Stdin | None = None,
    ) -> str:
        assert settings == config
        assert host == run.host
        assert stdin == transport.Stdin(run.owner)
        scripts.append(script)
        return ""

    def read(
        settings: model.Settings,
        host: model.Host,
        name: tuple[str, str],
        *,
        sent: bool,
        timeout: float,
    ) -> transport.Reading:
        assert sent
        assert settings == config
        assert host == run.host
        assert name == ("sample", metadata.load(CONFIG, "sample").owner)
        timeouts.append(timeout)
        return transport.Reading(
            "stopping", None, launched=True, session=False, text=""
        )

    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    mocker.patch.object(transport, "read", autospec=True, side_effect=read)
    assert lifecycle.kill(config, run) == 0
    assert timeouts == [min(30, grace + 2), 1]
    assert sleeps == [0.5]
    assert scripts == [
        remote_run.stop("sample", CONFIG.sockets_dir),
        remote_run.fallback("sample", CONFIG.sockets_dir),
    ]


@pytest.mark.parametrize("operation", ["shell", "read"])
@pytest.mark.parametrize("exhausted", [False, True])
def test_kill_retries_failed_transport(
    remote: Remote, mocker: MockerFixture, operation: str, exhausted: bool
) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    attempts = [
        ssh.TransportError,
        ssh.TransportError if exhausted else mocker.DEFAULT,
    ]
    shell = mocker.patch.object(
        transport,
        "shell",
        autospec=True,
        return_value="",
        side_effect=attempts if operation == "shell" else None,
    )
    read = mocker.patch.object(
        transport,
        "read",
        autospec=True,
        return_value=transport.Reading(
            "ended", 143, launched=True, session=False, text=""
        ),
        side_effect=attempts if operation == "read" else None,
    )

    if exhausted:
        with pytest.raises(
            model.Invalid,
            match=r"sample: could not reach host example-linux\. Stop not confirmed\.",
        ):
            lifecycle.kill(CONFIG, run)
    else:
        assert lifecycle.kill(CONFIG, run) == 0

    assert shell.call_count == (2 if operation == "shell" else 1)
    assert read.call_count == (2 if operation == "read" else int(not exhausted))


def test_kill_does_not_retry_collision(remote: Remote, mocker: MockerFixture) -> None:
    assert launch(remote) == 0
    run = metadata.load(CONFIG, "sample")
    shell = mocker.patch.object(
        transport, "shell", autospec=True, side_effect=transport.CollisionError
    )
    mocker.patch.object(
        transport,
        "read",
        autospec=True,
        side_effect=AssertionError("unexpected read after collision"),
    )

    with pytest.raises(transport.CollisionError):
        lifecycle.kill(CONFIG, run)
    shell.assert_called_once()


def test_wait_tmux_error_expires_without_rc(
    remote: Remote, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert launch(remote) == 0
    remote.configure(tmux_error="unrelated failure")
    ticking(monkeypatch, 240)
    assert command("wait") == 75
    assert not (remote.state / "sample.exit_code").exists()


def test_kill_ignores_stale_pending(
    remote: Remote, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert launch(remote) == 0
    remote.file(".exit_code.pending", "old partial result")
    ticking(monkeypatch)
    assert command("kill") == 0
    assert (remote.state / "sample.exit_code").read_text() == "137\n"
    assert (remote.state / "sample.exit_code.fallback").is_file()


def test_inspection_warning(remote: Remote, capsys: pytest.CaptureFixture[str]) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(session=False)
    remote.file(".exit_code", "0")
    assert command("wait") == 0
    assert (
        "Don't run git inside a run clone: it is agent-written. "
        "Use `tbhbdev agent log|diff NAME`." in capsys.readouterr().out
    )


def test_wait_keeps_an_unsandboxed_success(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote, "--account", "ops", "--unsandboxed", "o/r#1") == 0
    capsys.readouterr()
    remote.configure(session=False)
    remote.file(".exit_code", "0\n")
    expected = kept()
    assert command("wait") == 0
    assert expected in capsys.readouterr().out
    assert metadata.metadata_path("sample").exists()


def test_until_checks_once_after_deadline() -> None:
    sleeps: list[float] = []
    clock = {"monotonic": lambda: 10, "sleep": sleeps.append}
    checks: list[int] = []

    def condition() -> bool:
        checks.append(1)
        return True

    assert polling.until(condition, deadline=0, interval=1, **clock) is True
    assert checks == [1]


def test_until_sleeps_the_interval_until_the_condition_holds() -> None:
    sleeps: list[float] = []
    clock = {"monotonic": lambda: 0, "sleep": sleeps.append}
    answers = iter([False, False, True])

    assert (
        polling.until(lambda: next(answers), deadline=5, interval=0.25, **clock) is True
    )
    assert sleeps == [0.25, 0.25]


def test_until_returns_false_at_the_deadline() -> None:
    sleeps: list[float] = []
    now = iter([0, 1, 2])
    clock = {"monotonic": lambda: next(now), "sleep": sleeps.append}

    assert polling.until(lambda: False, deadline=2, interval=3, **clock) is False
    assert sleeps == [3, 3]


def test_collect_persists_and_deduplicates(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    run = metadata.load(CONFIG, "sample")
    end = (datetime.fromisoformat(run.started) + timedelta(seconds=30)).isoformat()
    remote.configure(session=False, tmux_error="unrelated failure")
    remote.file(".exit_code", "0\n")
    row = {"ended_at": end, "outcome": "success", "cause": "ok", "exit_code": 0}
    remote.file(".terminal.json", json.dumps(row))
    assert command("collect") == 0
    got = json.loads(capsys.readouterr().out)
    want = {"run_id": run.run_id, "run": "sample", "started_at": run.started}
    assert got == {**want, **row, "elapsed_seconds": 30.0}
    remote.file(".terminal.json", json.dumps({**row, "cause": "late", "exit_code": 9}))
    assert command("collect") == 0
    assert json.loads(capsys.readouterr().out) == got
    mocker.patch.object(
        transport, "read", autospec=True, side_effect=ssh.TransportError("down")
    )
    assert command("collect") == 0
    assert json.loads(capsys.readouterr().out) == got
    assert len((metadata.directory() / "receipts.jsonl").read_text().splitlines()) == 1
    saved = metadata.load(CONFIG, "sample")
    assert (saved.terminal_outcome, saved.elapsed) == (
        Outcome.SUCCESS,
        timedelta(seconds=30),
    )


def test_collect_unreachable_does_not_leak_legacy_elapsed(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    path = metadata.metadata_path("sample")
    rec = json.loads(path.read_text())
    end = (datetime.fromisoformat(rec["started"]) + timedelta(seconds=20)).isoformat()
    path.write_text(json.dumps({**rec, "ended_at": end, "exit_code": 0}))
    mocker.patch.object(
        transport, "read", autospec=True, side_effect=ssh.TransportError("down")
    )
    assert command("collect") == 1
    got = json.loads(capsys.readouterr().out)
    assert (got["outcome"], got["ended_at"], got["elapsed_seconds"]) == (
        "unknown",
        None,
        None,
    )


def test_collect_persists_a_failure_receipt(
    remote: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    run = metadata.load(CONFIG, "sample")
    end = (datetime.fromisoformat(run.started) + timedelta(seconds=45)).isoformat()
    # The terminal receipt is published before the separate exit-code file.
    remote.configure(tmux_error="unrelated failure")
    row = {"ended_at": end, "outcome": "failure", "cause": "exit 7", "exit_code": 7}
    remote.file(".terminal.json", json.dumps(row))
    assert command("collect") == 0
    got = json.loads(capsys.readouterr().out)
    assert {key: got[key] for key in row} == row
    assert got["elapsed_seconds"] == 45.0
    saved = metadata.load(CONFIG, "sample")
    assert (saved.terminal_outcome, saved.elapsed) == (
        Outcome.FAILURE,
        timedelta(seconds=45),
    )


def test_collect_lost_running_unreachable_and_legacy(
    remote: Remote, capsys: pytest.CaptureFixture[str], mocker: MockerFixture
) -> None:
    assert launch(remote) == 0
    capsys.readouterr()
    remote.configure(session=True)
    assert command("collect") == 1
    assert json.loads(capsys.readouterr().out)["outcome"] == "running"
    receipts = metadata.directory() / "receipts.jsonl"
    assert not receipts.exists()

    remote.configure(session=False)
    assert command("collect") == 0
    assert json.loads(capsys.readouterr().out)["exit_code"] is None

    remote.configure(tmux_error="unrelated failure")
    assert command("collect") == 1
    assert json.loads(capsys.readouterr().out)["outcome"] == "unknown"
    remote.file(".exit_code", "137\n")
    assert command("collect") == 0
    lost = json.loads(capsys.readouterr().out)
    assert (lost["outcome"], lost["cause"], lost["exit_code"]) == (
        "unknown",
        "lost",
        137,
    )
    assert (lost["ended_at"], lost["elapsed_seconds"]) == (None, None)
    assert command("collect") == 0
    assert json.loads(capsys.readouterr().out) == lost
    assert len(receipts.read_text().splitlines()) == 2
    want_lost = TerminalReceipt(lost["run_id"], None, Outcome.UNKNOWN, "lost", 137)
    assert metadata.load(CONFIG, "sample").receipt == want_lost

    mocker.patch.object(
        transport, "read", autospec=True, side_effect=ssh.TransportError("down")
    )
    assert command("collect") == 1
    assert json.loads(capsys.readouterr().out)["outcome"] == "unknown"

    path = metadata.metadata_path("sample")
    rec = json.loads(path.read_text())
    del rec["run_id"]
    path.write_text(json.dumps(rec))
    assert command("collect") == 1
    assert "run_id" in capsys.readouterr().err
