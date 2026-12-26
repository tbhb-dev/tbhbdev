"""The half that runs on the Windows machine. It's copied there, so stdlib only.

One run at a time: its supervisor holds `lock` in the root folder, and puts
itself into a job object that ends every process of the run when it exits.
"""

import getpass
import json
import os
import socket
import subprocess  # nosec B404 -- starts git, PowerShell and the harness
import sys
import time
from contextlib import contextmanager, suppress
from pathlib import Path
lazy import ctypes
lazy import msvcrt
lazy from collections.abc import Generator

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

    def spawn(self, argv: list[str], cwd: Path) -> None:
        """Start ARGV outside the SSH session, which ends its own processes."""
        script = "exit (Invoke-CimMethod Win32_Process -MethodName Create -Arguments "
        script += "@{CommandLine=$env:LINE; CurrentDirectory=$env:CWD}).ReturnValue"
        env = {**os.environ, "LINE": subprocess.list2cmdline(argv), "CWD": str(cwd)}
        subprocess.run(["powershell", "-Command", script], env=env, check=True)  # nosec B603 B607 -- fixed script, values pass as env


def git(repo: Path, *args: str) -> None:
    subprocess.run(["git", "-C", str(repo), *args], check=True)  # nosec B603 B607 -- fixed git subcommands, no shell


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


def start(root: Path, name: str, system: Windows) -> int:
    run = root / "runs" / name
    request = json.loads((run / "request.json").read_text("utf-8"))
    if held(system, root / "lock"):
        write(run / "exit_code", f"{REFUSED}\nanother run is active")
        print("another run is active; this machine takes one at a time")
        return REFUSED
    made_by = "Generated-by: tbhbdev command=agent-windows;version=1"
    if request["harness"] == "claude":
        llm = f"harness=claude-code;model=anthropic:{request['model']}"
        made_by = f"Generated-by: LLM {llm}"
    repo = root / "repos" / f"{request['repo']}.git"
    git(root, "init", "--quiet", "--bare", str(repo))
    # The launching host signs. An empty credential helper gives the run no token.
    config = {"user.name": request["user"], "user.email": request["email"]}
    config |= {"credential.helper": "", "core.autocrlf": "false"}
    for key, value in config.items():
        git(repo, "config", key, value)
    hook = repo / "hooks" / "commit-msg"
    hook.write_text(HOOK.format(made_by), newline="\n")
    hook.chmod(0o755)
    git(repo, "fetch", "--quiet", str(run / "base.bundle"), "HEAD")
    add = ("worktree", "add", "--quiet", "-b", f"agent/{name}", str(run / "tree"))
    git(repo, *add, request["base"])
    system.spawn([sys.executable, str(root / "host.py"), "supervise", name], root)
    return 0


def watch(run: Path, system: Windows) -> tuple[int, str]:
    """Run the harness until it ends, is stopped, or memory runs short."""
    env = {**os.environ, "GH_CONFIG_DIR": str(run / "gh"), "GIT_TERMINAL_PROMPT": "0"}
    argv = harness(json.loads((run / "request.json").read_text("utf-8")))
    with (run / "brief").open("rb") as brief, (run / "out").open("wb") as out:
        streams = {"stdin": brief, "stdout": out, "stderr": subprocess.STDOUT}
        child = subprocess.Popen(argv, cwd=run / "tree", env=env, **streams)  # nosec B603 -- starting the chosen harness is intended
        reason = ""
        while not reason and child.poll() is None:
            if (run / "stop").exists():
                reason = "stopped"
            elif system.free_bytes() < FLOOR:
                reason = "less than 6 GB of memory free"
            else:
                time.sleep(0.5)
        child.kill()  # does nothing when it has ended
        child.wait()
    return (STOPPED if reason else child.returncode), reason


def supervise(root: Path, name: str, system: Windows) -> int:
    run = root / "runs" / name
    with system.lock(run / "lock"), system.lock(root / "lock") as alone:
        write(run / "phase", "running")
        code, reason = REFUSED, "another run is active"
        if alone:
            system.join_job()
            code, reason = watch(run, system)
        # Exiting closes the job, which ends whatever the harness left behind.
        write(run / "exit_code", f"{code}\n{reason}")
    return 0


def status(root: Path, name: str, system: Windows, *, as_json: bool) -> int:
    """Answer in the form of `tbhbdev agent status`."""
    run = root / "runs" / name
    phase, code, reason = "launching", "unknown", ""
    if (run / "exit_code").exists():
        phase = "ended"
        code, _, reason = (run / "exit_code").read_text("utf-8").partition("\n")
    elif held(system, run / "lock"):
        phase = code = "running"
    elif (run / "phase").exists():
        phase, code = "dead", str(STOPPED)
    if as_json:
        answer = {"run": name, "phase": phase, "exit_code": code}
        answer |= dict.fromkeys(("branch", "pr", "publication", "exit_producer"))
        print(json.dumps(answer))
        return 0
    request = json.loads((run / "request.json").read_text("utf-8"))
    print(
        f"{name}: phase={phase} exit_code={code}{f' ({reason})' if reason else ''} "
        f"host={socket.gethostname()} account={getpass.getuser()} "
        f"started={request['started']} launcher={request['launcher']}"
    )
    return 0


def kill(root: Path, name: str, system: Windows) -> int:
    run = root / "runs" / name
    (run / "stop").touch()
    deadline = time.monotonic() + system.patience / 10
    while held(system, run / "lock"):
        if time.monotonic() >= deadline:
            print(f"{name}: still running. Stop not confirmed.")
            return 1
        time.sleep(0.1)
    if not (run / "exit_code").exists():
        write(run / "exit_code", f"{STOPPED}\nsupervisor lost")
    return 0


def main(argv: list[str], root: Path, system: Windows) -> int:
    verb, name, *flags = argv
    if not (root / "runs" / name / "request.json").exists():
        print(f"{name}: unknown run")
        return 1
    if verb == "status":
        return status(root, name, system, as_json="--json" in flags)
    verbs = {"start": start, "supervise": supervise, "kill": kill}
    return verbs[verb](root, name, system)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], Path(__file__).resolve().parent, Windows()))
