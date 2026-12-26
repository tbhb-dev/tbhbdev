"""`tbhbdev agent windows`: launch, watch and stop a run over SSH."""

import argparse
import json
import re
import shutil
import socket
import subprocess  # nosec B404
import sys
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
lazy from collections.abc import Callable

from tbhbdev.agent.model import Invalid
from tbhbdev.support import arguments, ssh

# The other half, copied to the machine at each launch.
HOST = Path(__file__).with_name("windows_host.py")
UNREACHABLE = 255


@dataclass(frozen=True)
class Machine:
    """A Windows machine over SSH, with PowerShell as its shell."""

    destination: str
    root: str = "E:/agent-runs"

    def host(self, *args: str) -> tuple[int, str]:
        """Run the copied half there, and return its exit status and output."""
        script = f"py -3.15 {self.root}/host.py {' '.join(args)}; exit $LASTEXITCODE"
        options = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=15")
        argv = (ssh.executable("ssh"), *options, self.destination, script)
        code, out, _ = ssh.run_args(self.destination, argv, timeout=600)
        return code, out.decode(errors="replace")

    def put(self, folder: Path) -> None:
        """Merge FOLDER into the root folder there."""
        scp = (ssh.executable("scp"), "-q", "-r", "-o", "BatchMode=yes")
        target = f"{self.destination}:{PurePosixPath(self.root).parent}/"
        subprocess.run([*scp, folder, target], check=True)  # nosec B603


def git(repo: Path, *args: str) -> str:
    argv = ["git", "-C", str(repo), *args]
    return subprocess.check_output(argv, text=True).strip()  # nosec B603


def launch(args: argparse.Namespace, machine: Machine) -> int:
    name, repo = args.name, args.repo
    lacks = not (args.brief and args.harness)
    if lacks or (args.harness == "claude" and not args.model):
        message = "launch needs --brief and --harness, and claude needs --model"
        raise Invalid(message)
    if machine.host("status", name)[0] == 0:
        message = f"{name}: the name is taken"
        raise Invalid(message)
    origin = git(repo, "remote", "get-url", "origin")
    request = {
        "repo": PurePosixPath(origin).name.removesuffix(".git"),
        "base": git(repo, "rev-parse", "HEAD"),
        "harness": args.harness,
        "model": args.model,
        "user": git(repo, "config", "user.name"),
        "email": git(repo, "config", "user.email"),
        "launcher": socket.gethostname().split(".")[0],
        "started": datetime.now(UTC).isoformat(timespec="seconds"),
    }
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / PurePosixPath(machine.root).name
        run = root / "runs" / name
        run.mkdir(parents=True)
        shutil.copy(HOST, root / "host.py")
        shutil.copy(args.brief, run / "brief")
        git(repo, "bundle", "create", "--quiet", str(run / "base.bundle"), "HEAD")
        (run / "request.json").write_text(json.dumps(request))
        machine.put(root)
    code, out = machine.host("start", name)
    if code:
        message = f"{name}: not started: {out.strip() or 'no answer'}"
        raise Invalid(message)
    print(f"{name}: launched base={request['base']} repo={request['repo']}")
    return 0


def relay(args: argparse.Namespace, machine: Machine) -> int:
    """Pass the machine's answer on, and say so when it can't give one."""
    flags = ["--json"] if args.json else []
    code, out = machine.host(args.verb, args.name, *flags)
    if code != UNREACHABLE:
        print(out, end="")
        return code
    if args.json:
        unknown = {"run": args.name, "phase": "unknown", "exit_code": "unknown"}
        unknown |= dict.fromkeys(("branch", "pr", "publication", "exit_producer"))
        print(json.dumps(unknown))
    message = f"{args.name}: host unreachable, run state unknown"
    raise Invalid(message)


def main(
    argv: list[str], prog: str, connect: Callable[[str], Machine] = Machine
) -> int:
    command = argparse.ArgumentParser(prog=prog)
    command.add_argument("verb", choices=("launch", "status", "kill"))
    command.add_argument("name")
    command.add_argument("--host", required=True, help="USER@HOST")
    command.add_argument("--json", action="store_true", help="for status")
    command.add_argument("--repo", type=Path, default=Path(), help="local clone")
    command.add_argument("--brief", type=Path)
    command.add_argument("--harness", choices=("claude", "script"))
    command.add_argument("--model", default="")
    args = arguments.parse(command, argv)
    if isinstance(args, int):
        return args
    # They go into a PowerShell command line, so each is one plain word.
    words = f"{args.name}/{args.host}/{args.model}"
    if not re.fullmatch(r"\w[\w.@-]*/\w[\w.@-]*/[\w.-]*", words):
        print(f"{prog}: invalid name, host or model: {words}", file=sys.stderr)
        return 2
    handler = launch if args.verb == "launch" else relay
    try:
        return handler(args, connect(args.host))
    except (Invalid, OSError, subprocess.CalledProcessError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1
