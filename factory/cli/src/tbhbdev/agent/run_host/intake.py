"""Read the host configuration and request before starting a run."""

import dataclasses
import json
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING
lazy import argparse

from tbhbdev.agent import runfiles, settings
from tbhbdev.agent.decisions import request
from tbhbdev.agent.model import Invalid
from tbhbdev.agent.ownership import RunExistsError
from tbhbdev.agent.run_host.state import Run
from tbhbdev.config import agent as config

if TYPE_CHECKING:
    from tbhbdev.agent.model import Claude, Host, RunRequest


def files_for(name: str) -> runfiles.RunFiles:
    home = Path.home()
    root = runfiles.state_home(home) / "tbhbdev" / "agent-runs"
    return runfiles.RunFiles(root, name)


def load(args: argparse.Namespace, tmpdir: Path) -> tuple[Run, str]:
    tmpdir = runfiles.private_dir(tmpdir / "tools")
    started = time.time()
    clock = time.monotonic()
    loaded = settings.load()
    host = select_host(loaded.hosts, args.host)
    home = Path.home()
    files = files_for(args.name)
    if files.path("request.json").exists() and args.request is not None:
        message = f"run {args.name!r} already exists"
        raise RunExistsError(message)
    raw = (
        sys.stdin.read()
        if args.request == "-"
        else Path(args.request or files.path("request.json")).read_text()
    )
    parsed = parse_request(raw, host, loaded.claude)
    text = Path(args.prompt or files.path("prompt")).read_text()
    if args.request is not None:
        files.receive(parsed)
    if args.prompt is not None and host.afakt is not None:
        # The client reads this file, and `text` has lost the line ends.
        exact = Path(args.prompt).read_text(newline="")
        runfiles.atomic(files.path("prompt"), exact)
    run = Run(
        files,
        parsed,
        loaded,
        host,
        home,
        tmpdir,
        started,
        clock + parsed.startup_deadline_seconds,
        steer=args.steer,
        launch_trace=args.traceparent,
    )
    return run, text


def select_host(hosts: tuple[Host, ...], name: str) -> Host:
    host = next((h for h in hosts if h.name == name), None)
    if host is None:
        message = f"host {name!r} is not configured"
        raise Invalid(message)
    return host


def parse_request(raw: str, host: Host, claude: Claude) -> RunRequest:
    data = json.loads(raw)
    if not isinstance(data, dict):
        message = "request must be a JSON object"
        raise Invalid(message)
    parsed = request.parse(data)
    if not parsed.unsandboxed:
        message = "request unsandboxed: full access is required"
        raise Invalid(message)
    if parsed.account not in host.accounts:
        message = f"account {parsed.account!r} is not enabled on {host.name}"
        raise Invalid(message)
    if parsed.claude_profile is not None:
        profile = config.find_profile(claude.profiles, parsed.claude_profile)
        if profile is None:
            message = (
                f"Claude capacity source {parsed.claude_profile!r} is not configured"
            )
            raise Invalid(message)
        parsed = dataclasses.replace(parsed, claude_profile=profile.name)
    return parsed
