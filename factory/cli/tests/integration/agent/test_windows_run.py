"""Both halves of a Windows run, with a local folder as the machine."""

import contextlib
import fcntl
import io
import json
import shutil
import subprocess  # nosec B404
import threading
import time
lazy from collections.abc import Generator
lazy from pathlib import Path

import pytest

from tbhbdev.agent import windows_host as host
from tbhbdev.agent import windows_run as command

SETUP = """git init -q repo && cd repo && git config user.name Agent &&
git config user.email agent@example.com && git commit -q --allow-empty -m base &&
git remote add origin https://x.invalid/o/demo.git"""
UNPUBLISHED = dict.fromkeys(("branch", "pr", "publication", "exit_producer"))


class System:
    """What `host.Windows` does, with flock, a thread and a set amount of memory."""

    free, patience = host.FLOOR, 30

    def free_bytes(self) -> int:
        return self.free

    def join_job(self) -> None:
        """A job object is Windows only."""

    @contextlib.contextmanager
    def lock(self, path: Path) -> Generator[bool]:
        with path.open("a+b") as file:
            try:
                fcntl.flock(file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                yield False
            else:
                yield True

    def spawn(self, argv: list[str], cwd: Path) -> None:
        self.thread = threading.Thread(target=host.main, args=(argv[2:], cwd, self))
        self.thread.start()


class Run:
    """Call the command in a clone, against a machine in a temporary folder."""

    def __init__(self, base: Path, capsys: pytest.CaptureFixture[str]) -> None:
        self.base, self.capsys, self.system = base, capsys, System()
        self.root = base / "agent-runs"

    def connect(self, destination: str) -> command.Machine:
        system, root = self.system, self.root

        class Local(command.Machine):
            def host(self, *args: str) -> tuple[int, str]:
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    there = root.exists()
                    code = host.main(list(args), root, system) if there else 2
                return code, out.getvalue()

            def put(self, folder: Path) -> None:
                shutil.copytree(folder, root, dirs_exist_ok=True)

        return Local(destination)

    def __call__(
        self, verb: str, name: str, *extra: str, brief: str = "sleep 60"
    ) -> tuple[int, str]:
        (self.base / "brief").write_text(brief)
        argv = [verb, name, "--host", "a@host.invalid", *extra]
        argv += ["--brief", str(self.base / "brief"), "--harness", "claude"]
        argv += ["--model", "claude-x", "--repo", str(self.base / "repo")]
        code = command.main(argv, "windows", connect=self.connect)
        return code, "".join(self.capsys.readouterr())


@pytest.fixture
def run(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Run:
    claude = tmp_path / ".local/bin/claude.exe"  # runs the brief as a shell script
    claude.parent.mkdir(parents=True)
    claude.write_text("#!/bin/sh\nexec sh\n")
    claude.chmod(0o755)
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")
    subprocess.run(["sh", "-c", SETUP], cwd=tmp_path, check=True)
    return Run(tmp_path, capsys)


def test_a_run_commits_and_answers_like_agent_status(run: Run) -> None:
    brief = "git commit -q --allow-empty -m 'feat: x' -m 'Co-Authored-By: y <y@z>'"
    assert run("launch", "one", brief=brief)[0] == 0
    ended = {"run": "one", "phase": "ended", "exit_code": "0"}
    run.system.thread.join(30)
    assert json.loads(run("status", "one", "--json")[1]) == ended | UNPUBLISHED
    assert "one: phase=ended exit_code=0 host=" in run("status", "one")[1]
    log = ["git", "-C", run.root / "repos/demo.git", "log", "-1", "--format=%an%n%B"]
    message = subprocess.check_output([*log, "agent/one"], text=True)
    trailer = "Generated-by: LLM harness=claude-code;model=anthropic:claude-x"
    assert message.split() == ["Agent", "feat:", "x", *trailer.split()]
    assert "name is taken" in run("launch", "one")[1]


def test_one_run_at_a_time_until_it_is_killed(run: Run) -> None:
    assert run("launch", "one")[0] == 0
    while not (run.root / "runs/one/phase").exists():
        time.sleep(0.05)
    assert "another run is active" in run("launch", "two")[1]
    assert host.main(["supervise", "two"], run.root, run.system) == 0
    assert "exit_code=75" in run("status", "two")[1]
    run.system.patience = 0
    assert "Stop not confirmed" in run("kill", "one")[1]
    run.system.patience = 100
    assert run("kill", "one") == (0, "")
    assert "exit_code=137 (stopped)" in run("status", "one")[1]


def test_short_memory_stops_a_run(run: Run) -> None:
    run.system.free = host.FLOOR - 1
    assert run("launch", "one")[0] == 0
    run.system.thread.join(30)
    assert "exit_code=137 (less than 6 GB" in run("status", "one")[1]


def test_a_lost_supervisor_reads_as_dead_and_kill_records_it(run: Run) -> None:
    run.system.spawn = lambda _argv, _cwd: None
    assert run("launch", "one")[0] == 0
    assert "phase=launching" in run("status", "one")[1]
    (run.root / "runs/one/phase").touch()
    assert "phase=dead exit_code=137" in run("status", "one")[1]
    assert run("kill", "one") == (0, "")
    assert "137 (supervisor lost)" in run("status", "one")[1]
    assert "unknown run" in run("status", "nope")[1]


def test_an_unreachable_host_leaves_the_state_unknown(run: Run) -> None:
    run.connect = command.Machine
    code, text = run("status", "one", "--json")
    assert (code, '"exit_code": "unknown"' in text) == (1, True)
    assert run("launch", "one")[0] == 1
    assert "invalid name" in run("kill", "one; reboot")[1]
