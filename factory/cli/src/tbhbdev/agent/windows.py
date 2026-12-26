"""`tbhbdev agent windows`: launch, watch and stop a run over SSH."""

import argparse
import json
import os
import re
import shutil
import subprocess  # nosec B404 -- runs git by design
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from pathlib import Path, PurePosixPath
from uuid import uuid4
lazy import ctypes
lazy import msvcrt
lazy from collections.abc import Generator

# The copy on the Windows machine uses the standard library.
lazy from tbhbdev.agent.model import Invalid
lazy from tbhbdev.support import arguments, ssh, terminal

UNREACHABLE = 255
ROOT = PurePosixPath("E:/agent-runs")
OPTIONS = ("-o", "BatchMode=yes", "-o", "ConnectTimeout=15")


def call(dest: str, tool: str, *args: str) -> tuple[int, str]:
    try:
        code, out, _ = ssh.run_args(dest, (ssh.executable(tool), *args), timeout=120)
    except ssh.TransportError:
        return UNREACHABLE, ""
    return code, terminal.terminal_text(out.decode(errors="replace"))


def host(destination: str, *args: str) -> tuple[int, str]:
    script = f"py -3.15 {ROOT}/host.py {' '.join(args)}; exit $LASTEXITCODE"
    return call(destination, "ssh", *OPTIONS, destination, script)


def git(*args: str, cwd: Path | None = None) -> str:
    return subprocess.check_output(["git", *args], cwd=cwd, text=True).strip()  # nosec B603 B607 -- fixed git subcommands only


def launch(args: argparse.Namespace) -> int:
    name, machine = args.name, args.host
    claude = str(args.harness) == "claude"
    if not (args.brief and args.harness) or claude != bool(args.model):
        message = f"{name}: lacks --brief, --harness or --model"
        raise Invalid(message)
    origin = PurePosixPath(git("remote", "get-url", "origin"))
    request = {
        "repo": origin.name.removesuffix(".git"),
        "base": git("rev-parse", "HEAD"),
        "harness": args.harness,
        "model": args.model,
        "user": git("config", "user.name"),
        "email": git("config", "user.email"),
    }
    attempt = uuid4().hex
    with tempfile.TemporaryDirectory() as temporary:
        root = Path(temporary) / ROOT.name
        run = root / attempt
        run.mkdir(parents=True)
        (run / attempt).touch()
        source = Path(__file__).read_text(encoding="utf-8")
        entry = "sys.exit(host_main(sys.argv[1:], Path(__file__).parent, Windows()))"
        (root / "host.py").write_text(f"{source}\n{entry}\n", encoding="utf-8")
        shutil.copy(args.brief, run / "brief")
        git("bundle", "create", "--quiet", str(run / "base.bundle"), "HEAD")
        (run / "request.json").write_text(json.dumps(request))
        target = f"{machine}:{ROOT.parent}/"
        code, out = call(machine, "scp", "-q", "-r", *OPTIONS, str(root), target)
    if code == 0:
        code, out = host(machine, "start", name, attempt)
    if code not in (0, REFUSED):
        code, _ = host(machine, "settle", name, attempt)
    if code == REFUSED:
        message = f"{name}: not started: {out.strip() or 'upload did not start a run'}"
        raise Invalid(message)
    if code:
        status = f"tbhbdev agent windows status {name} --host {machine}"
        message = f"{name}: launch state unknown. Run `{status}`"
        raise Invalid(message)
    print(f"{name}: launched base={request['base']} repo={request['repo']}")
    return 0


def relay(args: argparse.Namespace) -> int:
    """Pass the machine's answer on, and say so when it can't give one."""
    flags = ["--json"] if args.json else []
    code, out = host(args.host, args.verb, args.name, *flags)
    if code != UNREACHABLE:
        print(out, end="")
        return code
    if args.json:
        print_state(args.name, "unknown", "unknown")
    message = f"{args.name}: host unreachable, run state unknown"
    raise Invalid(message)


def main(argv: list[str], prog: str) -> int:
    command = argparse.ArgumentParser(prog=prog)
    command.add_argument("verb", choices=("launch", "status", "kill"))
    command.add_argument("name")
    command.add_argument("--host", required=True, help="USER@HOST")
    command.add_argument("--json", action="store_true", help="for status")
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
    try:
        return (launch if args.verb == "launch" else relay)(args)
    except (Invalid, OSError, subprocess.CalledProcessError) as exc:
        print(f"{prog}: {exc}", file=sys.stderr)
        return 1


FLOOR, STOPPED, REFUSED = 6 * 2**30, 137, 75
# No harness hooks run here, so this one writes the attribution line.
HOOK = """#!/bin/sh
grep -viE '^(co-authored-by|signed-off-by):' "$1" >"$1.run" && mv "$1.run" "$1"
git interpret-trailers --in-place --if-exists doNothing --trailer "{}" "$1"
"""


class Windows:  # pragma: no cover -- Windows calls; tests pass a fake
    """The operating system calls that only Windows has."""

    patience = 300  # tenths of a second that `kill` waits

    def __init__(self) -> None:
        # pyrefly: ignore[missing-attribute] -- Windows only, and pyrefly checks Linux
        self.kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    def join_job(self) -> None:
        """Put this process, and so all it starts, in a kill-on-close job."""
        k = self.kernel
        job = k.CreateJobObjectW(None, None)  # a small kernel handle
        limits = (ctypes.c_uint32 * 36)()  # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        limits[4] = 0x2000  # LimitFlags: KILL_ON_JOB_CLOSE
        ok = k.SetInformationJobObject(job, 9, limits, ctypes.sizeof(limits))
        if not ok or not k.AssignProcessToJobObject(job, ctypes.c_void_p(-1)):
            # pyrefly: ignore[missing-attribute] -- Windows only, and pyrefly checks Linux
            raise ctypes.WinError(ctypes.get_last_error())

    def free_bytes(self) -> int:
        status = (ctypes.c_uint64 * 8)(64)  # MEMORYSTATUSEX, dwLength 64
        self.kernel.GlobalMemoryStatusEx(status)
        return int(status[2])  # ullAvailPhys

    @contextmanager
    def lock(self, path: Path) -> Generator[bool]:
        with path.open("a+b") as file:
            mine = False
            with suppress(OSError):
                # pyrefly: ignore[missing-attribute] -- Windows only, and pyrefly checks Linux
                msvcrt.locking(file.fileno(), msvcrt.LK_NBLCK, 1)
                mine = True
            yield mine

    def spawn(self, cwd: Path, *args: str) -> None:
        """Start ARGV outside the SSH session, which ends its own processes."""
        script = "exit (Invoke-CimMethod Win32_Process -MethodName Create -Arguments "
        script += "@{CommandLine=$env:LINE; CurrentDirectory=$env:CWD}).ReturnValue"
        argv = [sys.executable, str(cwd / "host.py"), *args]
        env = {**os.environ, "LINE": subprocess.list2cmdline(argv), "CWD": str(cwd)}
        subprocess.run(["powershell", "-Command", script], env=env, check=True)  # nosec B603 B607 -- fixed script, values pass as env


def held(system: Windows, path: Path) -> bool:
    with system.lock(path) as mine:
        return not mine


def write(path: Path, text: str) -> None:
    part = path.with_suffix(".part")
    part.write_text(text, encoding="utf-8")
    part.replace(path)


def harness(request: dict[str, str]) -> list[str]:
    """The unmodified harness. Each one reads the brief on standard input."""
    if request["harness"] == "script":
        return [sys.executable, "-"]
    claude = str(Path.home() / ".local/bin/claude.exe")
    flags = "--dangerously-skip-permissions --verbose --output-format stream-json"
    return [claude, "-p", "--model", request["model"], *flags.split()]


def prepare(root: Path, run: Path) -> None:
    request = json.loads((run / "request.json").read_text("utf-8"))
    made_by = "Generated-by: tbhbdev command=agent-windows;version=1"
    if model := request["model"]:
        made_by = f"Generated-by: LLM harness=claude-code;model=anthropic:{model}"
    repo = root / "repos" / f"{request['repo']}.git"
    git("init", "--quiet", "--bare", str(repo), cwd=root)
    # The launching host signs. An empty credential helper gives the run no token.
    config = {"user.name": request["user"], "user.email": request["email"]}
    config |= {"credential.helper": "", "core.autocrlf": "false"}
    for key, value in config.items():
        git("config", key, value, cwd=repo)
    hook = repo / "hooks" / "commit-msg"
    hook.write_text(HOOK.format(made_by), newline="\n")
    hook.chmod(0o755)
    git("fetch", "--quiet", str(run / "base.bundle"), "HEAD", cwd=repo)
    add = ("worktree", "add", "--quiet", "-b", f"agent/{run.name}", str(run / "tree"))
    git(*add, request["base"], cwd=repo)


def settle(root: Path, run: Path, attempt: str) -> int:
    # This rename and the supervisor's rename compete for the same upload.
    with suppress(FileNotFoundError):
        shutil.rmtree((root / attempt).rename(root / f"{attempt}.cancelled"))
    return 0 if (run / attempt).exists() else REFUSED


def watch(run: Path, system: Windows) -> tuple[int, str]:
    """Run the harness until it ends, is stopped, or memory runs short."""
    env = {**os.environ, "GH_CONFIG_DIR": str(run / "gh"), "GIT_TERMINAL_PROMPT": "0"}
    argv = harness(json.loads((run / "request.json").read_text("utf-8")))
    with (run / "brief").open("rb") as brief, (run / "out").open("wb") as out:
        streams = {"stdin": brief, "stdout": out, "stderr": subprocess.STDOUT}
        child = subprocess.Popen(argv, cwd=run / "tree", env=env, **streams)  # nosec B603 -- starting the chosen harness is intended
        while child.poll() is None:
            stopped = (run / "stop").exists()
            if stopped or system.free_bytes() < FLOOR:
                child.kill()
                child.wait()
                return (
                    STOPPED,
                    "stopped" if stopped else "less than 6 GB of memory free",
                )
            time.sleep(0.5)
    return child.returncode, ""


def supervise(root: Path, run: Path, attempt: str, system: Windows) -> int:
    with system.lock(root / "lock") as alone, system.lock(run_lock(run)):
        if not alone or run.exists():
            return settle(root, run, attempt)
        run.parent.mkdir(exist_ok=True)
        try:
            (root / attempt).rename(run)
        except FileNotFoundError:
            return REFUSED
        system.join_job()
        prepare(root, run)
        code, reason = watch(run, system)
        write(run / "exit_code", f"{code}\n{reason}")
    return 0


def run_lock(run: Path) -> Path:
    # Open the lock before publishing the run directory.
    return run.parent.parent / f"{run.name}.lock"


def print_state(name: str, phase: str, code: str) -> None:
    fields = dict.fromkeys(("branch", "pr", "publication", "exit_producer"))
    print(json.dumps({"run": name, "phase": phase, "exit_code": code, **fields}))


def status(run: Path, system: Windows, *, as_json: bool) -> int:
    """Answer in the form of `tbhbdev agent status`."""
    phase, code = "dead", str(STOPPED)
    if held(system, run_lock(run)):
        phase = code = "running"
    reason = ""
    if (run / "exit_code").exists():
        phase = "ended"
        code, _, reason = (run / "exit_code").read_text("utf-8").partition("\n")
    if as_json:
        print_state(run.name, phase, code)
    else:
        detail = f" ({reason})" if reason else ""
        print(f"{run.name}: phase={phase} exit_code={code}{detail}")
    return 0


def kill(run: Path, system: Windows) -> int:
    (run / "stop").touch()
    deadline = time.monotonic() + system.patience / 10
    while held(system, run_lock(run)):
        if time.monotonic() >= deadline:
            print(f"{run.name}: still running. Stop not confirmed.")
            return 1
        time.sleep(0.1)
    if not (run / "exit_code").exists():
        write(run / "exit_code", f"{STOPPED}\nsupervisor lost")
    return 0


def host_main(argv: list[str], root: Path, system: Windows) -> int:
    verb, name, *flags = argv
    run = root / "runs" / name
    if verb in {"start", "settle"}:
        attempt = flags[0]
        if verb == "start" and not run.exists():
            system.spawn(root, "supervise", name, attempt)
            while (root / attempt).exists():
                time.sleep(0.1)
        result = settle(root, run, attempt)
        if result and verb == "start":
            print("name is taken" if run.exists() else "another run is active")
        return result
    if verb == "supervise":
        return supervise(root, run, flags[0], system)
    if not run.exists():
        print(f"{name}: unknown run")
        return 1
    if verb == "status":
        return status(run, system, as_json="--json" in flags)
    return kill(run, system)
