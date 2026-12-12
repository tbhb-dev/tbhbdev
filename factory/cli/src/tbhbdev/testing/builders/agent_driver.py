"""Executable transport fakes; all state belongs to the test directory."""

import io
import json
import os
import shlex
import subprocess  # nosec B404
import sys
import tarfile
from dataclasses import dataclass
from typing import TYPE_CHECKING

from tbhbdev import secrets, userconfig, version
from tbhbdev.agent import cli_bundle, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import runfiles_names as files
from tbhbdev.agent.decisions.remote.remote_shell import (
    ENSURE_RUN_DIR,
    owned,
    socket_root,
)
from tbhbdev.agent.decisions.remote_host import program
from tbhbdev.agent.launch import ship
from tbhbdev.agent.launch.decisions import bootstrap
from tbhbdev.support import ssh
from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path

    import pytest

    from tbhbdev.agent.launch.decisions.metadata import Run
    from tbhbdev.agent.model import Host, Settings
    from tbhbdev.agent.transport import Inputs

BODY = """\
import base64
import io
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path
root = Path(os.environ["EXAMPLE_REMOTE"])
control = json.loads((root / "control.json").read_text())
name = Path(sys.argv[0]).stem
args = sys.argv[1:]
data = sys.stdin.buffer.read() if name == "ssh" else b""
with (root / (name + ".jsonl")).open("a") as log:
    record = {"args": args, "stdin": base64.b64encode(data).decode()}
    log.write(json.dumps(record) + "\\n")
if name == "ssh":
    if len((root / "ssh.jsonl").read_text().splitlines()) > 20:
        raise AssertionError("ssh call budget exceeded")
    if "# tbhbdev-heal-probe" in args[-1]:
        versions = control.get("version_by_host", {})
        print(versions.get(args[-2], control["version"]))
        sys.exit(control.get("version_rc_by_host", {}).get(args[-2], 0))
    if "# tbhbdev-limits" in args[-1]:
        reading = control.get("limits", "0.5 4 12582912 6291456 100 0 - -")
        print(control.get("limits_by_host", {}).get(args[-2], reading))
        admitted = control.get("admitted_by_host", {}).get(
            args[-2], control.get("admitted")
        )
        if admitted is not None:
            print(admitted)
        if args[-2] in control.get("unfit_hosts", []):
            print("unfit")
        sys.exit(control.get("limits_rc", 0))
    plan = [] if "# tbhbdev-check-slot" in args[-1] else control.get("ssh", [])
    if plan:
        item = plan.pop(0)
        (root / "control.json").write_text(json.dumps(control))
        if item is not None:
            output = item.get("out", "")
            if output.count("\\n") >= 4:
                fields = output.split("\\n", 4)
                fields[0] = (fields[0] or "unknown").encode().hex()
                fields[1] = fields[1].encode().hex() if fields[1] else "-"
                output = "\\n".join(fields)
            print(output, end="")
            sys.exit(item.get("rc", 0))
    command = shlex.split(args[-1])
    assert command[:2] in (["/bin/bash", "-c"], ["/bin/zsh", "-c"])
    env = {"PATH": os.environ["PATH"], "EXAMPLE_REMOTE": str(root),
           "HOME": str(root / "home"), "XDG_STATE_HOME": str(root / "state"),
           "EXAMPLE_SSH_HOST": args[-2]}
    script = command[2].replace(
        "PATH=/usr/bin:/bin:/usr/sbin:/sbin", "PATH=" + os.environ["PATH"])
    script = script.replace("/tmp/example-sockets", str(root / "sockets"))
    result = subprocess.run(["/bin/sh", "-c", script], input=data, env=env)
    sys.exit(result.returncode)
if name == "tbhbdev":
    if args[:2] == ["agent", "check-slot"]:
        host, profile, limit, separator, *accounts = args[2:]
        assert host == os.environ["EXAMPLE_SSH_HOST"]
        assert profile in ("build", "review")
        assert int(limit) > 0
        assert separator == "--" and accounts
        if host in control.get("full_slot_hosts", []):
            print("full")
        sys.exit(control.get("slot_rc_by_host", {}).get(host, 0))
    assert args == ["--version"]
    print(control["version"])
elif name == "tmux":
    assert args[:2] == ["-S", str(root / "sockets/agents")]
    assert args[2:4] == ["-f", "/dev/null"]
    verb = args[4]
    if verb in ("has-session", "kill-session"):
        assert args[-2:] == ["-t", "=ag-sample"]
    if verb == "has-session":
        if control.get("tmux_error"):
            sys.stderr.write(control["tmux_error"])
            sys.exit(1)
        if not control.get("session", False):
            sys.stderr.write("can't find session: ag-sample")
            sys.exit(1)
        sys.exit(0)
    run = root / "state/tbhbdev/agent-runs"
    if verb == "new-session":
        # The launch span's `traceparent` rides last when the SDK is enabled.
        start = args[8:]
        if "--traceparent" in start:
            start = start[: start.index("--traceparent")]
        assert start[:7] == [str(root / "home/.local/bin/tbhbdev"),
                             "agent", "run", "sample",
                             "--host", os.environ["EXAMPLE_SSH_HOST"], "--owned"]
        assert start[7] == "--cli-sha256" and start[9] == "--scan-sha256"
        assert start[11:] == (["--steer"] if control.get("steer") else [])
        (run / "sample.run.lock").write_text("")
        control["session"] = True
        launch = control.get("launch", {"launched": ""})
        for suffix, text in launch.items():
            (run / ("sample." + suffix)).write_text(text)
        if "exit_code" in launch:
            control["session"] = False
    elif verb == "kill-session":
        if not control.get("session", False):
            sys.stderr.write("can't find session: ag-sample")
            sys.exit(1)
        control["session"] = False
        if control.get("kill_rc") is not None:
            (run / "sample.exit_code").write_text(control["kill_rc"])
    else:
        raise AssertionError(args)
    (root / "control.json").write_text(json.dumps(control))
elif name == "git":
    assert args[:2] == ["-c", "core.hooksPath=/dev/null"]
    index = 0
    while args[index] == "-c":
        index += 2
    if args[index].startswith("--git-dir="):
        assert args[index] == "--git-dir=" + str(
            root / "state/tbhbdev/agent-mirrors/github.com/"
            "example-org/example-repo.git")
        index += 1
    while args[index] == "-c":
        index += 2
    if args[index:index + 2] == ["-c", "diff.external="]:
        index += 2
    if args[index] == "--no-optional-locks":
        index += 1
    verb = args[index]
    assert verb == "ls-remote" or Path.cwd() == root / "home"
    if verb == "fetch":
        sys.exit(control.get("fetch_error", 0))
    if verb in ("log", "diff"):
        print(control.get(verb, verb + " output\\n"), end="")
        sys.exit(0)
    assert verb == "ls-remote"
    if args[-1] == "refs/heads/agent/sample":
        if control.get("branch", True):
            print("a" * 40 + "\\trefs/heads/agent/sample")
    else:
        print(control.get("refs", ""), end="")
else:
    raise AssertionError(name)
"""


@dataclass
class Remote:
    root: Path
    state: Path
    local: Path
    prompt: Path
    bin: Path

    def configure(self, **changes: object) -> None:
        path = self.root / "control.json"
        values = json.loads(path.read_text())
        values.update(changes)
        path.write_text(json.dumps(values))

    def records(self, tool: str, *, limits: bool = False) -> list[dict[str, object]]:
        """The calls to TOOL, without host probes unless LIMITS is true."""
        found = read_jsonl(self.root / f"{tool}.jsonl")
        return [
            r
            for r in found
            if limits
            or all(
                marker not in str(r["args"])
                for marker in (
                    "# tbhbdev-heal-probe",
                    "# tbhbdev-limits",
                    "# tbhbdev-check-slot",
                )
            )
        ]

    def file(self, suffix: str, text: str) -> None:
        (self.state / ("sample" + suffix)).write_text(text)


def send_inputs(
    config: Settings,
    host: Host,
    run: Run,
    _bundle: bytes,
    inputs: Inputs,
    timeout: float,
    _scan_config: str,
) -> None:
    # The fake host has no bundle: it claims the name and unpacks the inputs.
    entries = {files.REQUEST: inputs.request, files.PROMPT: inputs.prompt}
    if inputs.schema is not None:
        entries[files.SCHEMA] = inputs.schema
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        for suffix, text in entries.items():
            info = tarfile.TarInfo(run.name + suffix)
            info.mode, info.size = 0o600, len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
    name = run.name
    script = (
        socket_root(config.sockets_dir)
        + f"""tmux_state has-session ag-{name}
test "$present" -eq 0 || exit 73
"""
        + ENSURE_RUN_DIR
        + f"""IFS= read -r given || exit 73
set -C
for p in "$d/{name}."*; do
    if test -e "$p" || test -L "$p"; then exit 73; fi
done
( printf '%s\\n' "$given" > "$d/{name}{files.OWNER}" ) || exit 73
tar -xf - -C "$d"
"""
    )
    transport.shell(
        config,
        host,
        script,
        transport.Stdin(inputs.owner, buffer.getvalue()),
        timeout=timeout,
    )


def start_run(
    name: str,
    sockets_dir: str,
    host_name: str,
    digests: tuple[str, str],
    *,
    steer: bool = False,
) -> tuple[str, ...]:
    host = next(h for h in agent_settings.load().hosts if h.name == host_name)
    sha256, scan_sha256 = digests
    command = shlex.join(
        (
            "agent",
            "run",
            name,
            "--host",
            host_name,
            "--owned",
            "--cli-sha256",
            sha256,
            "--scan-sha256",
            scan_sha256,
        )
    )
    if steer:
        command += " --steer"
    return (
        "/bin/sh",
        "-c",
        owned(name)
        + socket_root(sockets_dir)
        + f'tmux -S "$s/agents" -f /dev/null new-session -d -s ag-{name} '
        + f"{program(host)} {command}",
    )


def setup(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Remote:
    root = tmp_path / "remote"
    root.mkdir()
    (root / "markers").mkdir()
    state = root / "state/tbhbdev/agent-runs"
    state.mkdir(parents=True)
    (
        root / "home/Code/github.com/example-org/example-repo/.worktrees/agent-sample"
    ).mkdir(parents=True)
    (
        root / "state/tbhbdev/agent-mirrors/github.com/example-org/example-repo.git"
    ).mkdir(parents=True)
    mirror = (
        root / "state/tbhbdev/agent-mirrors/github.com/example-org/example-repo.git"
    )
    (mirror / "objects").mkdir()
    (mirror / "refs").mkdir()
    (mirror / "HEAD").write_text("ref: refs/heads/main\n")
    tools = tmp_path / "bin"
    tools.mkdir()
    for name in ("ssh", "tmux", "git", "tbhbdev"):
        write_standalone_fake(
            tools / name,
            BODY.replace(
                'root = Path(os.environ["EXAMPLE_REMOTE"])',
                f"root = Path({str(root)!r})",
            ),
        )
    program = root / "home/.local/bin/tbhbdev"
    program.parent.mkdir(parents=True)
    program.symlink_to(tools / "tbhbdev")

    def executable(name: str) -> str:
        return str(tools / name)

    monkeypatch.setattr(ssh, "executable", executable)
    # The fake host has no bundle to ship; the launch only needs one to exist.
    monkeypatch.setattr(cli_bundle, "installed", lambda: (b"", "0" * 40, "0" * 64))
    monkeypatch.setattr(ship, "send", send_inputs)
    monkeypatch.setattr(bootstrap, "start", start_run)
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    config = userconfig.path()
    config.parent.mkdir(parents=True)
    config.write_text('[scan]\nconfig = "vault/item/scan"\n')

    def scan_text(_reference: str, **_kwargs: object) -> str:
        return '[[rules]]\nid = "tbhb-private-canary"\n'

    monkeypatch.setattr(secrets, "read", scan_text)
    (root / "control.json").write_text(json.dumps({"version": version.line()}))
    monkeypatch.setenv("EXAMPLE_REMOTE", str(root))
    monkeypatch.setenv("PATH", str(tools) + os.pathsep + os.environ["PATH"])
    local = tmp_path / "local-state"
    monkeypatch.setenv("XDG_STATE_HOME", str(local))
    prompt = tmp_path / "brief.md"
    prompt.write_text("Carry out the example.\n")
    return Remote(root, state, local, prompt, tools)


def write_standalone_fake(script: Path, body: str) -> None:
    """A standard-library-only fake, without site hooks that replay side effects."""
    source = script.with_name(script.name + ".py")
    source.write_text(body)
    command = shlex.join((sys.executable, "-S", str(source)))
    script.write_text(f'#!/bin/sh\nexec {command} "$@"\n')
    script.chmod(0o755)


def git_in(clone: Path, *args: str) -> str:
    result = subprocess.run(  # nosec B603
        ["/usr/bin/git", "-C", str(clone), *args],
        check=True,
        capture_output=True,
        text=True,
        env={
            "HOME": str(clone),
            "PATH": "/usr/bin:/bin",
            "LANG": "C",
            "GIT_CONFIG_NOSYSTEM": "1",
        },
    )
    return result.stdout.strip()


def mirror_in(host: Path) -> Path:
    source = host / "source"
    source.mkdir()
    git_in(source, "init", "-b", "main")
    (source / "example").write_text("base\n")
    git_in(source, "add", "example")
    commit_in(source, "base")
    git_in(source, "checkout", "-b", "agent/sample")
    (source / "example").write_text("pushed change\n")
    git_in(source, "add", "example")
    commit_in(source, "pushed change")
    git_in(source, "checkout", "main")
    origin = host / "origin.git"
    git_in(host, "clone", "--bare", str(source), str(origin))
    mirror = (
        host / "state/tbhbdev/agent-mirrors/github.com/example-org/example-repo.git"
    )
    git_in(host, "clone", "--mirror", origin.as_uri(), str(mirror))
    return mirror


def commit_in(clone: Path, message: str, author: str = "Example") -> None:
    git_in(
        clone,
        "-c",
        f"user.name={author}",
        "-c",
        "user.email=example@example.com",
        "commit",
        "-m",
        message,
    )


def launch_arguments(prompt: Path | str, *options: str) -> list[str]:
    return [
        "launch",
        "--host",
        "example-linux",
        "--repo",
        "example-org/example-repo",
        "--model",
        "example-model",
        "--effort",
        "high",
        "--profile",
        "build",
        *options,
        "sample",
        str(prompt),
    ]
