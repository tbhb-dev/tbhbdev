# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A run host on this machine whose reviews go to the stand-in for afakt.

`AfaktHost.run` starts a run in this process. `Bundled` takes the launcher's own
commands: its shell runs what the launcher sends over SSH, `uv` and `tmux` are
small stand-ins, and the bundle's processes meet no GitHub, secret or other run.
"""

import json
import os
import shlex
import sys
import time
from dataclasses import replace
from functools import partial
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace
from typing import TYPE_CHECKING, cast

import httpx2
import pytest

from tbhbdev import cue_runtime
from tbhbdev.agent import (
    admission,
    bazel_servers,
    cli_bundle,
    credentials,
    lifecycle,
    process_group,
    sweep,
    transport,
)
from tbhbdev.agent.decisions import request as requests
from tbhbdev.agent.decisions.cli_bundle import pack
from tbhbdev.agent.launch import ship
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.agent.launch.decisions.metadata import Run
from tbhbdev.agent.run_host import (
    afakt,
    bazel_cache,
    dispatcher,
    intake,
    sweep_first,
)
from tbhbdev.support import polling, ssh
from tbhbdev.testing.builders.agent import AFAKT, LINUX, settings
from tbhbdev.testing.builders.agent_config import EXAMPLE
from tbhbdev.testing.builders.agent_host_example import (
    constant,
    local_mirror_fetches,
    run_request,
)
from tbhbdev.testing.builders.remote_script import with_test_paths
from tbhbdev.testing.cue import CUE
from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures.afakt import ID

if TYPE_CHECKING:
    from pytest_mock import MockerFixture

    from tbhbdev.support.json import JSON
    from tbhbdev.testing.fixtures.afakt import Afakt

TABLE = """
[[agent.host]]
name = "example-afakt"
os = "linux"
shell = "bash"
account = "agent"
accounts = ["agent"]

[agent.host.afakt]
socket = "{socket}"
worker = "example"
image = "{image}"
llm_profiles = {{ codex = "codex:example", primary = "claude-code:example" }}
"""
# Stands in for the interpreter: Bazel's needs a path, which `-I` ignores.
PYTHON = """#!/bin/sh
env > "{0}/env"
cp "$4" "{0}/spec"
shift
PYTHONPATH="{1}" exec "{2}" "$@"
"""
PROMPT = b"First line.\r\nSecond line.\n"
GOING = (
    f"afakt launch: launch {ID} on worker example, which may go on if this run stops\n"
)
SCAN = '[[rules]]\nid = "tbhb-private-canary"\n'
TOOLS = {
    # `uv venv --python VERSION FOLDER` and `uv pip install --python PYTHON -r FILE`
    "uv": """
if test "$1" = venv; then exec {python} -m venv --without-pip "$4"; fi
site=$("$4" -I -c 'import sysconfig; print(sysconfig.get_path("purelib"))')
cp {root}/packages.pth {root}/sitecustomize.py "$site/"
""",
    # `tmux -S SOCKET -f /dev/null VERB ...` with one session, a background process
    "tmux": """
if test "$5" = new-session; then
    shift 8
    "$@" >{root}/session.log 2>&1 &
    echo $! >{root}/session
    exit
fi
session=$(cat {root}/session 2>/dev/null)
if ! kill -0 "$session" 2>/dev/null; then
    echo "can't find session: $7" >&2
    exit 1
fi
if test "$5" = kill-session; then kill -HUP "$session"; fi
""",
    "gitleaks": "echo '[]'\n",
    "prek": "exit 0\n",
}
# The bundle's first Python starts before its library is on the path.
SITE = """\
import contextlib
with contextlib.suppress(ImportError):
    from tbhbdev.testing.fixtures import afakt_host
    afakt_host.{isolate}({root!r}, {origin!r}, {cue!r})
"""
EXECUTE = ssh.execute


def ends(pid: int) -> bool:
    """Whether the process PID ends within some seconds."""
    return polling.until(
        lambda: process_group.leader_start(pid) is None,
        deadline=time.monotonic() + 10,
        interval=0.05,
    )


class AfaktHost:
    """A run host whose configuration, CONFIG, names SERVER in its table.

    REQUEST needs the fields of a review: its commit, attributes and harness.
    """

    def __init__(
        self, server: Afakt, config: Path, request: JSON, mocker: MockerFixture
    ) -> None:
        self.server, self.config, self.root = server, config, config.parent
        self.mocker = mocker
        table = TABLE.format(socket=server.server_address, image=AFAKT.image)
        # The host's own limit is above afakt's, so a request can exceed afakt's.
        limit = "max_run_minutes = 12"
        config.write_text(EXAMPLE.replace(f"{limit}0", f"{limit}1") + table)
        python = self.root / "python"
        path = os.pathsep.join(sys.path)
        python.write_text(PYTHON.format(self.root, path, sys.executable))
        python.chmod(0o755)
        fake = SimpleNamespace(executable=str(python))
        mocker.patch.object(afakt, "sys", autospec=False, new=fake)
        self.request: JSON = request | {"repo": "tbhb-dev/afakt", "timeout": 600}
        self.files = intake.files_for("example")

    def run(self, *options: str) -> int:
        """Start the run as run-host does, with a prompt from outside its files."""
        request, prompt = self.root / "request", self.root / "prompt"
        request.write_text(json.dumps(requests.to_dict(run_request(**self.request))))
        prompt.write_bytes(PROMPT)
        named = ("--host", "example-afakt", "--prompt", str(prompt))
        return dispatcher.main(["example", str(request), *named, *options], "run")

    def waiting(self) -> None:
        """Return once the client has posted and waits for the result."""
        for _ in range(2):
            assert self.server.answered.acquire(timeout=30)

    def sweep(self) -> None:
        """Sweep this host's runs, away from the machine's own Bazel folders."""
        for module, name in ((bazel_cache, "VAR_TMP"), (bazel_servers, "MEMORY_DISK")):
            new = self.root / name
            self.mocker.patch.object(module, name, autospec=False, new=new)
        sweep.main([], "sweep")

    def log(self) -> str:
        return self.files.path("log").read_text()

    def client(self) -> tuple[set[str], JSON]:
        """The client's variables, without the stand-in shell's own, and its SPEC."""
        lines = (self.root / "env").read_text().splitlines()
        names = {line.partition("=")[0] for line in lines} - {"PWD", "SHLVL", "_"}
        return names, cast("JSON", json.loads((self.root / "spec").read_text()))


def github(root: Path, method: str, url: str, **_options: object) -> httpx2.Response:
    """Record a request, and answer it from `github.json`."""
    with (root / "github.jsonl").open("a") as log:
        log.write(json.dumps([method, url]) + "\n")
    answers = json.loads((root / "github.json").read_text())
    kind = "compare" if "/compare/" in url else method
    request = httpx2.Request(method, url)
    return httpx2.Response(200, json=answers[kind], request=request)


def isolate(root: str, origin: str, cue: str) -> None:
    """Replace what a process of the bundle would reach outside ROOT."""
    folder, patches = Path(root), pytest.MonkeyPatch()
    for target, name, value in (
        (admission, "ROOT", folder / "admission"),
        (bazel_servers, "listing", constant("")),
        (credentials, "installation_token", constant("fake")),
        (cue_runtime, "resolve", constant(Path(cue))),
        (httpx2, "request", partial(github, folder)),
        (sweep_first, "run_sweep", constant(None)),
    ):
        patches.setattr(target, name, value)
    local_mirror_fetches(patches, Path(origin), "afakt")


async def shell(args: tuple[str, ...], data: bytes) -> tuple[int, bytes, bytes]:
    """Run the script in ARGS, an SSH command line, on this machine."""
    script = with_test_paths(shlex.split(shlex.split(args[-1])[2])[2])
    return await EXECUTE(("/bin/sh", "-c", script), data)


class Bundled:
    """HOST with the launcher's side of one run, for a change in ORIGIN."""

    def __init__(self, host: AfaktHost, origin: Path, github_answers: JSON) -> None:
        self.root, self.settings = host.root, settings()
        self._install(origin, host.mocker)
        (self.root / "github.json").write_text(json.dumps(github_answers))
        search = f'host_path = ["{self.root / "bin"}"]\naudit_dir'
        host.config.write_text(host.config.read_text().replace("audit_dir", search, 1))
        request = run_request(**host.request | {"max_concurrent_runs": 1})
        table = replace(AFAKT, socket=str(host.server.server_address))
        target = replace(
            LINUX, name="example-afakt", afakt=table, max_concurrent_runs=1
        )
        started = "2026-12-29T00:00:00+00:00"
        self.run = Run("example", target, request, started, "example-owner")
        self.slot = (self.root / "admission", target, request.profile, 1)

    def _install(self, origin: Path, mocker: MockerFixture) -> None:
        root, tools = self.root, self.root / "bin"
        tools.mkdir()
        python = shlex.quote(sys.executable)
        for name, body in TOOLS.items():
            text = body.replace("{root}", shlex.quote(str(root)))
            (tools / name).write_text("#!/bin/sh\n" + text.replace("{python}", python))
            (tools / name).chmod(0o755)
        packages = [path for path in sys.path if "site-packages" in path]
        (root / "packages.pth").write_text("".join(f"{path}\n" for path in packages))
        site = SITE.format(
            isolate=isolate.__name__,
            root=str(root),
            origin=str(origin),
            cue=str(CUE.absolute()),
        )
        (root / "sitecustomize.py").write_text(site)
        path = f"{tools}{os.pathsep}{os.environ['PATH']}"
        mocker.patch.dict(os.environ, PATH=path)
        mocker.patch.object(ssh, "executable", autospec=True, return_value="ssh")
        mocker.patch.object(ssh, "execute", autospec=True, side_effect=shell)

    def start(self) -> None:
        """Send the bundle and the inputs as the launcher does, and start the run."""
        run, lib = self.run, cli_bundle.PACKAGE.parent
        package = {
            path.relative_to(lib).as_posix(): path.read_bytes()
            for path in cli_bundle.PACKAGE.rglob("*")
            if path.is_file()
        }
        bundle, digest = pack(package, {}, identity="b" * 40, distributions={})
        run.cli_sha256 = digest
        body = json.dumps(requests.to_dict(run.request))
        inputs = transport.Inputs(body, PROMPT.decode(), None, run.owner)
        ship.send(self.settings, run.host, run, bundle, inputs, 60, SCAN)
        digests = (digest, sha256(SCAN.encode()).hexdigest())
        sockets = self.settings.sockets_dir
        command = bootstrap.start(run.name, sockets, run.host.name, digests)
        owner = transport.Stdin(run.owner, b"1\n")
        transport.call(self.settings, run.host, command, owner, timeout=60)

    def wait(self) -> int:
        """Wait for the run as `agent wait` does, but ask more often."""
        return lifecycle.wait(self.settings, self.run, sleep=lambda _: time.sleep(0.2))

    def ended(self) -> bool:
        """Whether the session ends, after the run has written its end."""
        return ends(int((self.root / "session").read_text()))

    def posts(self) -> list[str]:
        calls = cast("list[list[str]]", read_jsonl(self.root / "github.jsonl"))
        return [url for method, url in calls if method == "POST"]
