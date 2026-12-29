# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Send one prompt to the local afakt server, wait, and print the answer.

`python -I -m tbhbdev.agent.afakt_client SPEC RECORD`, with the prompt on stdin.
SPEC is a JSON file: `socket`, `parent` (the starter's process number),
`seconds` (the client's own deadline) and `request`, everything for the POST
except `prompt`. RECORD is created before the POST, so a second start with the
same RECORD sends nothing.
"""

import json
import os
import re
import sys
import threading
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
lazy from collections.abc import Callable
lazy from typing import IO

import httpx2

from tbhbdev.support.files import write_atomic
from tbhbdev.support.json import as_dict, as_str

LAUNCH_ID = re.compile(r"agent_launch_[0-7][0-9a-hjkmnp-tv-z]{25}")


class Failed(Exception):  # noqa: N818 -- the message says what happened
    """The client ends without an answer."""


@dataclass(frozen=True)
class Spec:
    """The SPEC file's values."""

    socket: str
    parent: int
    seconds: float
    request: dict[str, object]

    def __post_init__(self) -> None:
        values = (self.socket, self.parent, self.seconds, self.request)
        kinds = (str, int, (int, float), dict)
        typed = all(map(isinstance, values, kinds, strict=True))
        if not typed or not as_str(self.worker):
            message = "SPEC has a value of the wrong type, so nothing was sent"
            raise Failed(message)
        settings = as_dict(self.request.get("harness_settings")) or {}
        commands = settings.get("allowed_commands")
        if not isinstance(commands, list) or not commands:
            message = "the request has no allowed commands, so nothing was sent"
            raise Failed(message)

    @property
    def worker(self) -> object:
        return self.request.get("worker")


@dataclass(frozen=True)
class Timing:
    """Seconds to wait for the POST, for one read and between two reads."""

    post: float = 90
    read: float = 10
    poll: float = 5


class Lines:
    """The launch lines on stderr. The latest one also goes to stdout on failure."""

    latest = "afakt launch: nothing was sent"

    def say(self, text: str) -> None:
        """Print a launch line at once."""
        self.latest = f"afakt launch: {text}"
        print(self.latest, file=sys.stderr, flush=True)


def watch(
    spec: Spec,
    lines: Lines,
    done: threading.Event,
    exit_: Callable[[int], object],
    out: int = 1,
) -> None:
    """End the process if the parent is gone or the deadline has passed."""
    deadline = time.monotonic() + spec.seconds
    while True:
        late = 124 if time.monotonic() >= deadline else 0
        code = 1 if os.getppid() != spec.parent else late
        if code:
            # `os._exit` skips Python's buffers. A closed or full pipe mustn't
            # keep the process.
            with suppress(OSError):
                os.set_blocking(out, False)
                os.write(out, f"{lines.latest}\n".encode())
            exit_(code)
            return
        if done.wait(1):
            return


def body_of(answer: httpx2.Response) -> dict[str, object]:
    """The answer's JSON object; empty if it has none."""
    try:
        return as_dict(answer.json()) or {}
    except ValueError:
        return {}


def status_of(answer: httpx2.Response) -> str:
    return f"{answer.status_code} {body_of(answer).get('code', '')}"


def submit(client: httpx2.Client, spec: Spec, prompt: str, lines: Lines) -> str:
    """Send the request once; return the ID of the launch that may run."""
    unknown = (
        f"sent to worker {spec.worker}; without an ID below, nobody knows"
        " whether it runs"
    )
    lines.say(unknown)
    try:
        answer = client.post(
            "/api/v1/agent-launch-requests", json=spec.request | {"prompt": prompt}
        )
    except httpx2.HTTPError as exc:
        message = f"{unknown}: no answer ({type(exc).__name__})"
        raise Failed(message) from None
    # The server names the launch in `Location` also when it answers an error.
    location = answer.headers.get("Location", "")
    launch_id = location.removeprefix("/api/v1/agent-launches/")
    launch_id = launch_id.removesuffix("/result")
    if not LAUNCH_ID.fullmatch(launch_id):
        message = f"{unknown}: the server answered {status_of(answer)}"
        raise Failed(message)
    if body_of(answer).get("launch_id", launch_id) != launch_id:
        message = f"{unknown}: Location and body name different launches"
        raise Failed(message)
    return launch_id


def read(client: httpx2.Client, path: str, timeout: float) -> httpx2.Response | str:
    """Read once: the answer, or why the server gave none."""
    try:
        answer = client.get(path, timeout=timeout)
    except httpx2.TransportError as exc:
        return type(exc).__name__
    return "503" if answer.status_code == httpx2.codes.SERVICE_UNAVAILABLE else answer


def ended(
    answer: httpx2.Response, launch_id: str, name: str
) -> dict[str, object] | None:
    """The result of an ended launch, or None while it runs."""
    body = body_of(answer)
    if answer.status_code not in (200, 202) or body.get("launch_id") != launch_id:
        message = f"{name}: no result for this launch: {status_of(answer)}"
        raise Failed(message)
    return None if body.get("outcome") == "running" else body


def wait(
    client: httpx2.Client, launch_id: str, name: str, lines: Lines, timing: Timing
) -> dict[str, object]:
    """Read the result until the launch has ended."""
    path = f"/api/v1/agent-launches/{launch_id}/result"
    gap = False
    while True:
        answer = read(client, path, timing.read)
        if isinstance(answer, str):
            if not gap:
                lines.say(f"{name}: no answer from the server ({answer}); asking again")
            gap = True
        else:
            if gap:
                lines.say(f"{name}: the server answers again")
            gap = False
            if (result := ended(answer, launch_id, name)) is not None:
                return result
        time.sleep(timing.poll)


def launch(spec: Spec, record: Path, prompt: str, lines: Lines, timing: Timing) -> int:
    """Run one launch; return the exit code."""
    try:
        descriptor = os.open(record, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        message = f"the record {record.name} exists, so nothing was sent"
        raise Failed(message) from None
    with os.fdopen(descriptor, "w") as out:
        json.dump({"worker": spec.worker, "launch_id": None}, out)
    with httpx2.Client(
        transport=httpx2.HTTPTransport(uds=spec.socket),
        trust_env=False,
        base_url="http://localhost",
        timeout=timing.post,
    ) as client:
        launch_id = submit(client, spec, prompt, lines)
        known = {"worker": spec.worker, "launch_id": launch_id}
        write_atomic(record, json.dumps(known))
        name = f"launch {launch_id} on worker {spec.worker}"
        going = f"{name}, which may go on if this run stops"
        lines.say(going)
        result = wait(client, launch_id, going, lines, timing)
    outcome = result.get("outcome")
    if outcome == "succeeded":
        print(result.get("stdout", ""), end="", flush=True)
        print(result.get("stderr", ""), end="", file=sys.stderr, flush=True)
        return 0
    lines.say(f"{name}: {outcome}, {result.get('reason')}")
    return 124 if outcome == "timed-out" else 1


def main(
    argv: list[str],
    stdin: IO[bytes] | None = None,
    exit_: Callable[[int], object] = os._exit,
    timing: Timing | None = None,
) -> int:
    """Run the launch of SPEC under a watchdog; return the exit code."""
    lines = Lines()
    done = threading.Event()
    code = 1
    try:
        spec_path, record = map(Path, argv)
        spec = Spec(**json.loads(spec_path.read_bytes()))
        watched = (spec, lines, done, exit_)
        threading.Thread(target=watch, args=watched, daemon=True).start()
        prompt = (stdin or sys.stdin.buffer).read().decode()
        code = launch(spec, record, prompt, lines, timing or Timing())
    except Failed as exc:
        lines.say(str(exc))
    finally:
        if code:
            print(lines.latest, flush=True)
        done.set()
    return code


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
