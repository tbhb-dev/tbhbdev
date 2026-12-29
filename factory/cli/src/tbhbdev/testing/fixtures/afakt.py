# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A stand-in for the afakt server, on a Unix socket."""

import json
import socketserver
import tempfile
import threading
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from typing import TYPE_CHECKING, cast, override

if TYPE_CHECKING:
    from collections.abc import Callable, Generator

ID = "agent_launch_01m9x00000000000000000000a"
POSTED = (202, {"launch_id": ID}, f"/api/v1/agent-launches/{ID}/result")
RUNNING = (202, {"launch_id": ID, "outcome": "running"})
type Answer = str | tuple[int, object] | tuple[int, object, str]


def ended(
    outcome: str = "succeeded", launch_id: str = ID, stdout: str = "the answer\n"
) -> Answer:
    body = {"launch_id": launch_id, "outcome": outcome, "reason": "why"}
    return 200, body | {"stdout": stdout, "stderr": "a note\n"}


def after(wait: Callable[[], object], answer: Answer) -> Callable[[], Answer]:
    """ANSWER, held back until WAIT returns."""

    def held() -> Answer:
        wait()
        return answer

    return held


class Afakt(socketserver.ThreadingUnixStreamServer):
    """Give one scripted answer to each request, in order.

    An answer is `(status, body)` or `(status, body, location)`, or a function
    that returns one. "drop" closes without one, "hang" sends none until the test
    ends, and "refuse" answers that the launch runs and then takes the socket away
    for a moment.
    """

    def __init__(self, path: Path) -> None:
        self.answers: list[Answer | Callable[[], Answer]] = []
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
        server.answered.release()
        if callable(answer):
            answer = answer()
        if answer == "refuse":
            path = Path(str(server.server_address))
            away = path.rename(f"{path}.away")
            threading.Timer(0.3, away.rename, [path]).start()
            answer = RUNNING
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

    def do_POST(self) -> None:
        self.do_GET()

    @override
    def log_message(self, format: str, *args: object) -> None:
        """A Unix socket has no client address to log."""


@contextmanager
def serving() -> Generator[Afakt]:
    """Run a server until the block ends."""
    # A Unix socket's path has to be short.
    with (
        tempfile.TemporaryDirectory(dir="/tmp") as folder,
        Afakt(Path(folder) / "s") as server,
    ):
        threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        yield server
        server.release.set()
        server.shutdown()
