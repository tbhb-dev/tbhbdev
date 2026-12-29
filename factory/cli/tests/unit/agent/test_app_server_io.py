"""Exercise the run host's steering relay with fake app-server streams."""

import asyncio
import io
import json
import os
import socketserver
import stat
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast, override
from unittest.mock import AsyncMock, Mock

import pytest

from tbhbdev.agent import afakt_client, app_server
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

if TYPE_CHECKING:
    from collections.abc import Iterator

THREAD = '{"type":"thread.started","thread_id":"thread"}\n'


INACTIVE = "Codex thread has no active turn"


MESSAGE = "next\u00a0line\nthen this"


def test_socket_path_fits_macos_with_long_run_name() -> None:
    root = Path("/Users/agent/.local/state/tbhbdev/agent-runs")
    assert len(os.fsencode(app_server.socket_path(root, "a" * 51))) < 104


@pytest.fixture
def live_log(isolated_home: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    log = isolated_home / ".xdg-state/tbhbdev/agent-runs/sample.out"
    log.parent.mkdir(parents=True)
    log.write_text(THREAD)
    monkeypatch.setattr(sys, "stdin", io.StringIO(MESSAGE))
    return log


def reply(payload: dict[str, object], size: int = 0) -> bytes:
    body = json.dumps(payload).encode().ljust(size)
    if len(body) < 126:
        return bytes((129, len(body))) + body
    width = 2 if len(body) < 65536 else 8
    kind = 126 if width == 2 else 127
    return bytes((129, kind)) + len(body).to_bytes(width, "big") + body


def turn_reply(*turns: dict[str, str], size: int = 0) -> bytes:
    return reply({"id": 2, "result": {"data": turns}}, size)


def stream(response: bytes) -> bytes:
    upgrade = b"HTTP/1.1 101 Switching Protocols\r\n\r\n"
    ready = reply({"id": 1, "result": {}}) + reply({"method": "turn/started"})
    return upgrade + ready + response + reply({"id": 3, "result": {}})


@pytest.mark.usefixtures("live_log")
@pytest.mark.parametrize(
    ("wire", "error"),
    [
        (stream(turn_reply({"status": "inProgress", "id": "active"}, size=66000)), ""),
        (stream(turn_reply({"status": "completed"}, size=128)), INACTIVE),
        (stream(turn_reply()), INACTIVE),
        (
            stream(reply({"id": 2, "error": {"message": "thread not loaded"}})),
            "thread not loaded",
        ),
        (stream(b"\x88\x00"), app_server.UNLOADED),
        (b"HTTP/1.1 403 Forbidden\r\n\r\n", app_server.UNLOADED),
    ],
)
def test_send_host_proxy(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    wire: bytes,
    error: str,
    isolated_home: Path,
) -> None:
    codex = isolated_home / ".npm-global" / "bin" / "codex"
    codex.parent.mkdir(parents=True)
    codex.touch(mode=0o700)
    monkeypatch.setenv("PATH", str(isolated_home))
    writer = SimpleNamespace(write=Mock(), drain=AsyncMock())
    frame = Mock(wraps=app_server.frame)
    monkeypatch.setattr(app_server, "frame", frame)

    async def connect(
        *command: str, env: dict[str, str], **_options: int
    ) -> SimpleNamespace:
        assert command[:4] == (str(codex), "app-server", "proxy", "--sock")
        assert env["PATH"].startswith(f"{isolated_home}:")
        assert "/usr/local/bin" in env["PATH"].split(":")
        reader = asyncio.StreamReader()
        reader.feed_data(wire)
        reader.feed_eof()
        return SimpleNamespace(
            stdin=writer, stdout=reader, kill=Mock(), communicate=AsyncMock()
        )

    monkeypatch.setattr(asyncio, "create_subprocess_exec", connect)
    assert run_agent(["send-host", "sample"]) == 0
    assert capsys.readouterr().out.strip() == error
    if not error:
        assert json.loads(frame.call_args.args[0]) == {
            "id": 3,
            "method": "turn/steer",
            "params": {
                "threadId": "thread",
                "expectedTurnId": "active",
                "input": [{"type": "text", "text": MESSAGE, "text_elements": []}],
            },
        }


def test_send_host_without_log_reports_unloaded(
    live_log: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    live_log.unlink()
    assert app_server.main(["sample"], "send-host") == 0
    assert capsys.readouterr().out.strip() == app_server.UNLOADED


def test_frame_supports_long_messages() -> None:
    assert app_server.frame(b"x" * 65536)[:10] == b"\x81\xff" + (65536).to_bytes(
        8, "big"
    )


# The afakt client's tests are here, because a test file of their own would
# take test_reach_budget over its 407 files.
ID = "agent_launch_01m9x00000000000000000000a"
LOCATION = f"/api/v1/agent-launches/{ID}/result"
POSTED = (202, {"launch_id": ID}, LOCATION)
RUNNING = (202, {"launch_id": ID, "outcome": "running"})
LINE = "afakt launch: "
REQUEST: dict[str, object] = {
    "worker": "example",
    "harness_settings": {"allowed_commands": [{"command": "cat"}]},
}
FAST = afakt_client.Timing(read=0.2, poll=0.01)
type Answer = str | tuple[int, object] | tuple[int, object, str]
STARTER = """
import json, os, pathlib, subprocess, sys
spec = pathlib.Path(sys.argv[1])
spec.write_text(json.dumps(json.loads(spec.read_text()) | {"parent": os.getpid()}))
subprocess.run([sys.executable, "-m", "tbhbdev.agent.afakt_client", *sys.argv[1:]])
"""


def ended(outcome: str = "succeeded", launch_id: str = ID) -> Answer:
    body = {"launch_id": launch_id, "outcome": outcome, "reason": "why"}
    return 200, body | {"stdout": "the answer\n", "stderr": "a note\n"}


class Afakt(socketserver.ThreadingUnixStreamServer):
    """Give one scripted answer to each request, in order.

    An answer is `(status, body)` or `(status, body, location)`. "drop" closes
    without one, "hang" sends none until the test ends, and "refuse" answers
    that the launch runs and then takes the socket away for a moment.
    """

    def __init__(self, path: Path) -> None:
        self.answers: list[Answer] = []
        self.seen: list[tuple[str, object]] = []
        self.answered = threading.Semaphore(0)
        self.release = threading.Event()
        super().__init__(str(path), AfaktHandler)


class AfaktHandler(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        server = cast("Afakt", self.server)
        length = int(self.headers.get("Content-Length", 0))
        sent = json.loads(self.rfile.read(length) or b"null")
        server.seen.append((self.command, sent))
        answer = server.answers.pop(0)
        if answer == "refuse":
            path = Path(str(server.server_address))
            away = path.rename(f"{path}.away")
            threading.Timer(0.3, away.rename, [path]).start()
            answer = RUNNING
        server.answered.release()
        if answer == "hang":
            server.release.wait()
        if isinstance(answer, str):
            return
        status, body, *location = answer
        self.send_response(status)
        for value in location:
            self.send_header("Location", value)
        self.end_headers()
        self.wfile.write(b"" if body is None else json.dumps(body).encode())

    do_POST = do_GET  # noqa: N815 -- the base class calls this name

    @override
    def log_message(self, format: str, *args: object) -> None:
        """A Unix socket has no client address to log."""


@pytest.fixture
def afakt() -> Iterator[Afakt]:
    # A Unix socket's path has to be short.
    with (
        tempfile.TemporaryDirectory(dir="/tmp") as folder,
        Afakt(Path(folder) / "s") as server,
    ):
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        yield server
        server.release.set()
        server.shutdown()


def arguments(server: Afakt, tmp_path: Path, **changes: object) -> list[str]:
    spec = {"socket": server.server_address, "parent": os.getppid(), "seconds": 30}
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec | {"request": REQUEST} | changes))
    return [str(path), str(tmp_path / "record.json")]


def run_client(args: list[str]) -> int:
    prompt = io.BytesIO(b"the prompt\r\n")
    exits: list[int] = []
    code = afakt_client.main(args, prompt, exits.append, FAST)
    assert not exits
    return code


@pytest.mark.parametrize(
    ("outcome", "code"),
    [("succeeded", 0), ("timed-out", 124), ("failed", 1), ("lost", 1)],
)
def test_each_outcome_has_its_exit_code(
    outcome: str,
    code: int,
    afakt: Afakt,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    afakt.answers = [POSTED, RUNNING, ended(outcome)]
    args = arguments(afakt, tmp_path)
    assert run_client(args) == code
    out, err = capsys.readouterr()
    record = Path(args[1])
    assert json.loads(record.read_text()) == {"worker": "example", "launch_id": ID}
    assert stat.S_IMODE(record.stat().st_mode) == 0o600
    assert afakt.seen[0] == ("POST", REQUEST | {"prompt": "the prompt\r\n"})
    assert f"{LINE}sent to worker example" in err
    assert f"{LINE}launch {ID} on worker example, which may go on" in err
    if code:
        assert out == f"{LINE}launch {ID} on worker example: {outcome}, why\n"
    else:
        assert out == "the answer\n"
        assert err.endswith("a note\n")


@pytest.mark.parametrize(
    ("answers", "said"),
    [
        ([(500, {"code": "internal-error"})], "answered 500 internal-error"),
        ([(500, None)], "answered 500"),
        ([(202, ["x"], "/elsewhere")], "answered 202"),
        ([(202, {"launch_id": "other"}, LOCATION)], "name different launches"),
        ([(500, {}, LOCATION), (404, {"code": "no-launch"})], "404 no-launch"),
        ([POSTED, (500, {"launch_id": ID})], "no result for this launch: 500"),
        ([POSTED, ended(launch_id="other")], "no result for this launch: 200"),
        (["drop"], "no answer (RemoteProtocolError)"),
    ],
)
def test_the_request_is_posted_once(
    answers: list[Answer],
    said: str,
    afakt: Afakt,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    afakt.answers = list(answers)
    assert run_client(arguments(afakt, tmp_path)) == 1
    out = capsys.readouterr().out
    assert out.startswith(LINE)
    assert said in out
    assert "the answer" not in out
    assert [method for method, _ in afakt.seen].count("POST") == 1


@pytest.mark.parametrize(
    ("changes", "said"),
    [
        ({}, "the record record.json exists"),
        ({"seconds": "30"}, "wrong type"),
        ({"request": {}}, "wrong type"),
        ({"request": {"worker": "example"}}, "no allowed commands"),
        (
            {"request": REQUEST | {"harness_settings": {"allowed_commands": []}}},
            "no allowed commands",
        ),
    ],
)
def test_nothing_is_sent(
    changes: dict[str, object],
    said: str,
    afakt: Afakt,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    if not changes:
        (tmp_path / "record.json").touch()
    assert run_client(arguments(afakt, tmp_path, **changes)) == 1
    assert said in capsys.readouterr().out
    assert not afakt.seen


def test_a_gap_of_the_server_still_ends_in_the_result(
    afakt: Afakt, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    away = (503, {"code": "temporal-unavailable"})
    afakt.answers = [POSTED, "refuse", away, "drop", "hang", ended()]
    assert run_client(arguments(afakt, tmp_path)) == 0
    out, err = capsys.readouterr()
    assert out == "the answer\n"
    assert err.count("no answer from the server (ConnectError); asking again") == 1
    assert err.count("asking again") == 1
    assert err.count("the server answers again") == 1


def test_a_server_that_never_answers_ends_at_the_deadline(
    afakt: Afakt, tmp_path: Path
) -> None:
    afakt.answers = ["hang"]
    args = arguments(afakt, tmp_path, parent=os.getpid(), seconds=2)
    done = subprocess.run(
        [sys.executable, "-m", "tbhbdev.agent.afakt_client", *args],
        input=b"",
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert done.returncode == 124
    assert done.stdout.startswith(f"{LINE}sent to worker example".encode())


@pytest.mark.parametrize("answers", [["hang"], [POSTED, RUNNING]])
def test_the_client_ends_when_its_parent_dies(
    answers: list[Answer], afakt: Afakt, tmp_path: Path
) -> None:
    afakt.answers = list(answers)
    command = [sys.executable, "-c", STARTER, *arguments(afakt, tmp_path)]
    with subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE
    ) as starter:
        for _ in answers:
            assert afakt.answered.acquire(timeout=20)
        starter.kill()
        # The client holds the pipe, so this returns only after it has ended.
        out, _ = starter.communicate(timeout=4)
    assert out.startswith(LINE.encode())
    assert len(afakt.seen) == len(answers)


@pytest.mark.parametrize(("orphan", "code"), [(1, 1), (0, 124)])
def test_the_watchdog_ends_despite_a_closed_pipe(orphan: int, code: int) -> None:
    reader, writer = os.pipe()
    os.close(reader)
    # The second case passes the first check, so the watchdog waits once.
    spec = afakt_client.Spec("s", os.getppid() + orphan, 0.5, REQUEST)
    codes: list[int] = []
    lines = afakt_client.Lines()
    afakt_client.watch(spec, lines, threading.Event(), codes.append, writer)
    os.close(writer)
    assert codes == [code]
