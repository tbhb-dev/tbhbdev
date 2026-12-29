"""Exercise local run-end sweep rules, dry-run, isolation, and summary exit codes."""

import fcntl
import getpass
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import time
from types import SimpleNamespace
from typing import TYPE_CHECKING
from unittest.mock import Mock

import httpx2
import pytest

from tbhbdev import userconfig
from tbhbdev.agent import bazel_servers, process_group, runfiles
from tbhbdev.agent.decisions import runfiles_names
from tbhbdev.agent.run_host import bazel_cache
from tbhbdev.testing.files import read_jsonl
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

if TYPE_CHECKING:
    from pathlib import Path

REAL_BUSY = bazel_servers.busy


def _age(base: Path) -> None:
    past = time.time() - 3 * 86400
    os.utime(base, (past, past))


def _srv(b: Path, ws: Path, pid: int) -> str:
    (b / "server").mkdir(parents=True, exist_ok=True)
    (b / "server/server.pid.txt").write_text(f"{pid}\n")
    flags = f"--output_base={b}\0--workspace_directory={ws}"
    (b / "server/cmdline").write_text(f"bazel(w)\0{flags}")
    _age(b)
    return f"{os.getuid()} {pid} 1 1 bazel(w) {flags.replace(chr(0), ' ')} -f"


class _Env:
    def __init__(
        self, h: Path, r: Path, mp: pytest.MonkeyPatch, cap: pytest.CaptureFixture[str]
    ) -> None:
        self.h, self.r, self.mp, self.cap = h, r, mp, cap

    def mk(self, name: str, st: str = "running") -> tuple[Path, Path]:
        wt = (self.h / f"wt-{name}").resolve()
        wt.mkdir(exist_ok=True)
        b = bazel_cache.bazel_bases(self.h, str(wt))[0]
        b.mkdir(parents=True, exist_ok=True)
        _age(b)
        row = json.dumps(
            {
                "run": name,
                "host": "example-host",
                "account": "example-account",
                "worktree": str(wt),
                "state": st,
            }
        )
        with (self.r / runfiles.INDEX).open("a") as out:
            out.write(row + "\n")
        (self.r / f"{name}.phase").write_text(st)
        return wt, b

    def srvs(self, *rows: str) -> None:
        self.mp.setattr(bazel_servers, "listing", Mock(return_value="\n".join(rows)))

    def cache_root(self, *, darwin: bool = False) -> Path:
        self.mp.setattr(sys, "platform", "darwin" if darwin else "linux")
        rel = "Library/Caches/bazel" if darwin else ".cache/bazel"
        path = self.h / rel / f"_bazel_{getpass.getuser()}"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def idle_base(
        self, root: Path, name: str, age: float = 3 * 86400, pid: str | None = None
    ) -> Path:
        path = root / name
        path.mkdir(parents=True, exist_ok=True)
        if pid is not None:
            (path / "server").mkdir(exist_ok=True)
            (path / "server/server.pid.txt").write_text(pid)
        stamp = time.time() - age
        os.utime(path, (stamp, stamp))
        return path

    def write_config(self, text: str) -> None:
        path = userconfig.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def run(self, *args: str) -> tuple[int, str, str]:
        rc = run_agent(["sweep", *args])
        out, err = self.cap.readouterr()
        return rc, out, err

    def check(
        self, out: str, c: tuple[int, int, int, int], disk: int = 40, ko: int = 0
    ) -> None:
        ck = f"checkouts_removed=0 checkouts_kept_unpushed=0 checkouts_kept_other={ko}"
        tail = f"outputs_removed={c[2]} {ck} errors={c[3]} disk={disk}%"
        want = f"summary: ended={c[0]} servers_stopped={c[1]} {tail}"
        assert [ln for ln in out.splitlines() if ln.startswith("summary:")] == [want]


@pytest.fixture
def env(
    isolated_home: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> _Env:
    disk = SimpleNamespace(total=100, used=40, free=60)
    monkeypatch.setattr(bazel_cache, "VAR_TMP", isolated_home / "vt")
    monkeypatch.setattr(bazel_servers, "MEMORY_DISK", isolated_home / "shm")
    monkeypatch.setattr(bazel_servers, "listing", Mock(return_value=""))
    monkeypatch.setattr(bazel_servers, "busy", Mock(return_value=False))
    monkeypatch.setattr(shutil, "disk_usage", Mock(return_value=disk))
    runs = runfiles.state_home(isolated_home) / runfiles_names.DIRECTORY
    return _Env(isolated_home, runfiles.private_dir(runs), monkeypatch, capsys)


@pytest.mark.parametrize("key", ["rc", "exit_code"])
def test_end_index_rewrites_the_exit_code(env: _Env, key: str) -> None:
    index = env.r / runfiles.INDEX
    index.write_text(json.dumps({"run": "stale", "state": "running", key: None}) + "\n")
    (env.r / f"stale.{key}").write_text("0\n")

    result, _, _ = env.run()

    assert result == 0
    row = read_jsonl(index)[-1]
    assert row["exit_code"] == 0
    assert "rc" not in row
    assert (env.r / "stale.exit_code").read_text() == "0\n"


def test_end_row_is_stamped_with_the_current_layout_version(env: _Env) -> None:
    index = env.r / runfiles.INDEX
    index.write_text(json.dumps({"run": "stale", "state": "running"}) + "\n")

    result, _, _ = env.run()

    assert result == 0
    row = read_jsonl(index)[-1]
    assert row["index_v"] == runfiles.INDEX_VERSION
    assert row["exit_code"] == 137


def _lost_run(env: _Env, post: Mock) -> None:
    env.mp.setattr(
        "tbhbdev.agent.settings.load",
        Mock(return_value=SimpleNamespace(otel_endpoint="http://log")),
    )
    env.mp.setattr(httpx2, "post", post)
    env.mk("lost")


def test_lost_run_end_record_is_sent(env: _Env) -> None:
    post = Mock()
    _lost_run(env, post)

    rc, _, _ = env.run()

    assert rc == 0
    post.assert_called_once()
    assert post.call_args.args == ("http://log/v1/logs",)
    [resource] = json.loads(post.call_args.kwargs["content"])["resourceLogs"]
    [record] = resource["scopeLogs"][0]["logRecords"]
    assert {"key": "process.exit.code", "value": {"intValue": "137"}} in record[
        "attributes"
    ]
    body = json.loads(record["body"]["stringValue"])
    assert (body["run"], body["end_reason"]) == ("lost", "process gone")
    assert body["usage_slices"] == [
        {
            "run_id": "lost",
            "account": "example-account",
            "basis": "unmeasured",
            **dict.fromkeys(("units", "allowance", "reset_start", "reset_end")),
        }
    ]


def test_lost_run_end_record_exports_provider_usage_slice(env: _Env) -> None:
    post = Mock()
    _lost_run(env, post)
    receipt = {
        "run_id": "lost",
        "account": "example-account",
        "started_at": 10,
        "ended_at": 20,
        "charged_units": 15,
        "windows": [{"reset_start": 0, "reset_end": 100, "allowance": 200}],
    }
    (env.r / "lost.provider-usage.json").write_text(json.dumps(receipt))

    rc, _, _ = env.run()

    assert rc == 0
    [resource] = json.loads(post.call_args.kwargs["content"])["resourceLogs"]
    body = json.loads(resource["scopeLogs"][0]["logRecords"][0]["body"]["stringValue"])
    assert body["usage_slices"] == [
        {
            "run_id": "lost",
            "account": "example-account",
            "units": 15,
            "allowance": 200,
            "reset_start": 0.0,
            "reset_end": 100.0,
            "basis": "measured",
        }
    ]


def test_lost_run_with_unusable_config_sends_nothing(env: _Env) -> None:
    post = Mock()
    _lost_run(env, post)
    env.mp.setattr(
        "tbhbdev.agent.settings.load",
        Mock(side_effect=userconfig.ConfigError("unusable")),
    )

    rc, _, _ = env.run()

    assert rc == 0
    post.assert_not_called()


def test_dry_run_sends_nothing(env: _Env) -> None:
    post = Mock()
    _lost_run(env, post)

    env.run("--dry-run")

    post.assert_not_called()


@pytest.mark.parametrize("failure", [OSError("refused"), httpx2.ConnectError("down")])
def test_send_failure_leaves_the_sweep_unchanged(env: _Env, failure: Exception) -> None:
    _lost_run(env, Mock(side_effect=failure))

    rc, out, err = env.run()

    assert rc == 0
    env.check(out, (1, 0, 1, 0), ko=1)
    assert err == ""
    assert (env.r / "lost.exit_code").read_text() == "137\n"
    assert runfiles.latest(env.r)["lost"]["end_reason"] == "process gone"


def test_live_kept_dead_marked_ended_and_orphans_cleaned(env: _Env) -> None:
    r = env.r
    _, b_lk = env.mk("live-lock")
    wt_pg, b_pg = env.mk("live-pgid")
    _, b_dead = env.mk("dead-run")
    (r / "dead-run.run.lock").write_text("")
    (r / "dead-run.pgid").write_text('{"pgid": 999999999, "boot": "old", "start": "1"}')
    (r / "phase-only.phase").write_text("workspace")

    def fake_start(pid: int) -> str | None:
        return "s" if pid in {os.getpid(), 6001} else None

    env.mp.setattr(process_group, "leader_start", fake_start)
    process_group.record(runfiles.RunFiles(r, "live-pgid"), os.getpid())
    custom = env.h / "shm" / "live-custom"
    env.srvs(_srv(custom, wt_pg, 6001))
    p = b_dead.parent
    orphan, inst, ext = p / ("a" * 32), p / "install", p / ("b" * 32)
    for d in (orphan, inst, ext / "server"):
        d.mkdir(parents=True)
    _age(orphan)
    _age(ext)
    (ext / "server/server.pid.txt").write_text(str(os.getpid()))
    with (r / "live-lock.run.lock").open("w") as lk:
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, out, _ = env.run()
    assert rc == 0
    env.check(out, (2, 0, 2, 0), ko=1)
    assert (b_lk.is_dir(), b_pg.is_dir(), custom.is_dir()) == (True, True, True)
    assert (r / "live-lock.phase").read_text() == "running"
    assert not (r / "live-pgid.exit_code").exists()
    assert (r / "dead-run.phase").read_text() == "ended"
    assert (r / "dead-run.exit_code").read_text() == "137\n"
    assert "process gone" in (r / "dead-run.log").read_text()
    assert runfiles.latest(r)["dead-run"]["end_reason"] == "process gone"
    assert (r / "phase-only.phase").read_text() == "ended"
    assert (b_dead.exists(), orphan.exists()) == (False, False)
    assert (inst.is_dir(), ext.is_dir()) == (True, True)


@pytest.mark.parametrize("args", [(), ("--dry-run",)])
def test_recent_base_without_pid_survives(env: _Env, args: tuple[str, ...]) -> None:
    _, ended = env.mk("recent-ended", "ended")
    recent, old = ended.parent / ("a" * 32), ended.parent / ("b" * 32)
    recent.mkdir()
    old.mkdir()
    _age(old)
    ended.touch()

    rc, out, _ = env.run(*args)

    assert rc == 0
    env.check(out, (0, 0, 1, 0), ko=1)
    assert str(old) in out
    assert recent.is_dir()
    assert ended.is_dir()
    assert old.exists() == bool(args)


@pytest.mark.parametrize(("old", "keep"), [(True, False), (False, False), (True, True)])
def test_sweep_removes_shipped_build_records_with_the_checkout(
    env: _Env, *, old: bool, keep: bool
) -> None:
    tree = env.r / "example"
    tree.mkdir()
    ended = time.time() - (8 * 86400 if old else 0)
    runfiles.append(
        env.r,
        {"run": "example", "state": "ended", "worktree": str(tree), "ended": ended},
    )
    folder = env.r / "example.cli"
    folder.mkdir()
    (folder / "example.txt").write_text("example build")
    archive = env.r / "example.cli.tar"
    archive.write_text("example archive")
    record = env.r / "example.build"
    record.write_text("example record")
    sent = env.r / "example.review.sent"
    sent.touch()
    marker = env.r / "example.keep"
    if keep:
        marker.touch()
    env.mp.setattr("tbhbdev.agent.sweep._checkout_state", Mock(return_value="remove"))

    index = env.r / runfiles.INDEX
    before = index.read_bytes()
    rc, out, _ = env.run()

    assert rc == 0
    assert index.read_bytes() == before
    assert "remove run files" not in out
    assert tree.exists() is (not old)
    assert marker.exists() is keep
    for path in (folder, archive, record, sent):
        assert path.exists() is (keep or not old)


@pytest.mark.parametrize(
    ("dry_run", "had_worktree"), [(False, True), (False, False), (True, True)]
)
def test_sweep_prunes_old_run_files_without_a_worktree(
    env: _Env, *, dry_run: bool, had_worktree: bool
) -> None:
    row = {"run": "expired", "state": "ended", "ended": time.time() - 8 * 86400}
    worktree = {"worktree": str(env.h / "removed-worktree")} if had_worktree else {}
    runfiles.append(env.r, {**row, **worktree})
    index = env.r / runfiles.INDEX
    before = index.read_bytes()
    log = env.r / "expired.log"
    log.write_text("run log\n")
    folder = env.r / "expired"
    folder.mkdir()
    args = ("--dry-run",) if dry_run else ()

    rc, out, _ = env.run(*args)

    assert rc == 0
    assert index.read_bytes() == before
    prefix = "dry-run: " if dry_run else ""
    assert f"{prefix}remove run files expired" in out.splitlines()
    assert log.exists() is dry_run
    assert folder.exists() is dry_run
    if dry_run:
        assert log.read_text() == "run log\n"
    else:
        assert "remove run files" not in env.run()[1]
        assert index.read_bytes() == before


@pytest.mark.parametrize(
    "name", ["recent", "present", "kept", "locked", "live-group", "unknown-end"]
)
def test_sweep_preserves_ineligible_run_files(env: _Env, name: str) -> None:
    days = 6 if name == "recent" else 8
    ended = {} if name == "unknown-end" else {"ended": time.time() - days * 86400}
    tree = env.h / "worktree"
    if name == "present":
        tree.mkdir()
    runfiles.append(
        env.r, {"run": name, "state": "ended", "worktree": str(tree), **ended}
    )
    index = env.r / runfiles.INDEX
    before = index.read_bytes()
    log = env.r / f"{name}.log"
    log.write_text("run log\n")
    if name == "kept":
        (env.r / f"{name}.keep").touch()
    if name == "live-group":
        env.mp.setattr(process_group, "leader_start", Mock(return_value="example"))
        process_group.record(runfiles.RunFiles(env.r, name), os.getpid())

    with (env.r / f"{name}.run.lock").open("w") as lock:
        if name == "locked":
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        rc, out, _ = env.run()

    assert rc == 0
    assert index.read_bytes() == before
    assert log.read_text() == "run log\n"
    assert "remove run files" not in out


def test_old_base_of_run_started_after_snapshot_survives(env: _Env) -> None:
    wt = (env.h / "wt-new-owner").resolve()
    base = bazel_cache.bazel_bases(env.h, str(wt))[0]
    base.mkdir(parents=True)
    _age(base)

    def register(*_args: object) -> str:
        env.mk("new-owner")
        process_group.record(runfiles.RunFiles(env.r, "new-owner"), os.getpid())
        return ""

    env.mp.setattr(bazel_servers, "listing", register)
    rc, out, _ = env.run()

    assert rc == 0
    env.check(out, (0, 0, 0, 0))
    assert base.is_dir()


def test_ended_run_stops_bazel_by_process_and_removes_output(env: _Env) -> None:
    wt, base = env.mk("ended-run", "ended")
    env.mp.setattr(subprocess, "run", client := Mock())
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"]) as p:
        try:
            env.srvs(_srv(base, wt, p.pid))
            rc, out, _ = env.run()
            assert p.wait(timeout=2) == -signal.SIGKILL
        finally:
            p.kill()
    client.assert_not_called()
    assert (rc, base.exists()) == (0, False)
    env.check(out, (0, 1, 1, 0), ko=1)


def test_server_without_a_live_run_is_reclaimed_with_its_processes(env: _Env) -> None:
    live, live_base = env.mk("live-run")
    process_group.record(runfiles.RunFiles(env.r, "live-run"), os.getpid())
    lost = env.h / "Code/github.com/example/repo/.worktrees/agent-lost-run"
    lost.mkdir(parents=True)
    own = env.h / "Code/github.com/example/repo"
    base = bazel_cache.bazel_bases(env.h, str(lost))[0]
    manual = bazel_cache.bazel_bases(env.h, str(own))[0]
    sleeper = [sys.executable, "-c", "import time; time.sleep(300)"]
    with subprocess.Popen(sleeper) as srv, subprocess.Popen(sleeper) as child:
        try:
            rows = [
                _srv(base, lost, srv.pid),
                f"{os.getuid()} {child.pid} {srv.pid} {child.pid} test-simulator",
                _srv(live_base, live, 999_999_997),
                _srv(manual, own, 999_999_996),
            ]
            env.srvs(*rows)
            rc, out, _ = env.run()
            assert srv.wait(timeout=5) == -signal.SIGKILL
            assert child.wait(timeout=5) == -signal.SIGTERM
        finally:
            srv.kill()
            child.kill()
    assert (rc, base.exists(), live_base.is_dir(), manual.is_dir()) == (
        0, False, True, True,
    )  # fmt: skip
    assert "stop bazel server" in out


def test_busy_server_without_a_live_run_is_kept(env: _Env) -> None:
    lost = env.h / "Code/github.com/example/repo/.worktrees/by-hand"
    lost.mkdir(parents=True)
    base = bazel_cache.bazel_bases(env.h, str(lost))[0]
    env.mp.setattr(bazel_servers, "busy", Mock(return_value=True))
    with subprocess.Popen([sys.executable, "-c", "import time; time.sleep(300)"]) as p:
        try:
            env.srvs(_srv(base, lost, p.pid))
            rc, out, _ = env.run()
            assert p.poll() is None
        finally:
            p.kill()
    assert (rc, base.is_dir()) == (0, True)
    assert "stop bazel server" not in out
    env.check(out, (0, 0, 0, 0))


@pytest.mark.skipif(
    shutil.which("lsof", path="/usr/bin:/usr/sbin") is None, reason="no lsof"
)
def test_server_is_busy_while_a_client_is_connected(tmp_path: Path) -> None:
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        (tmp_path / "server").mkdir()
        (tmp_path / "server/command_port").write_text(f"127.0.0.1:{port}\n")
        assert not REAL_BUSY(tmp_path, os.getpid())
        with socket.create_connection(("127.0.0.1", port)):
            conn, _ = listener.accept()
            with conn:
                assert REAL_BUSY(tmp_path, os.getpid())
        assert not REAL_BUSY(tmp_path, os.getpid())


def test_server_whose_port_cannot_be_read_counts_as_busy(tmp_path: Path) -> None:
    assert REAL_BUSY(tmp_path, os.getpid())


def test_server_whose_client_list_fails_counts_as_busy(
    env: _Env, tmp_path: Path
) -> None:
    (tmp_path / "server").mkdir()
    (tmp_path / "server/command_port").write_text("[::1]:1\n")
    failed = subprocess.CompletedProcess([], 2, stdout="")
    env.mp.setattr(subprocess, "run", Mock(return_value=failed))
    assert REAL_BUSY(tmp_path, os.getpid())


def test_hung_server_stop_does_not_stop_sweep(env: _Env) -> None:
    wt_h, b_h = env.mk("hung-run", "ended")
    wt_ok, b_ok = env.mk("ok-run", "ended")
    env.srvs(_srv(b_h, wt_h, 999_999_998), _srv(b_ok, wt_ok, 999_999_999))
    env.mp.setattr(process_group, "leader_start", Mock(return_value="s"))
    env.mp.setattr(
        bazel_servers, "stop", Mock(side_effect=["server alive", "exit_code=0"])
    )
    rc, out, err = env.run()
    assert (rc, "server alive" in err) == (0, True)
    assert (b_h.is_dir(), b_ok.exists()) == (True, False)
    env.check(out, (0, 1, 1, 1), ko=2)


def test_dry_run_changes_nothing(env: _Env) -> None:
    wt, base = env.mk("dry")
    env.srvs(_srv(base, wt, 5001))
    env.mp.setattr(process_group, "leader_start", Mock(return_value="s"))
    env.mp.setattr(bazel_servers, "stop", stop := Mock(return_value="exit_code=0"))
    before = sorted(p.name for p in env.r.iterdir())
    rc, out, _ = env.run("--dry-run")
    assert (rc, sorted(p.name for p in env.r.iterdir())) == (0, before)
    for want in ("mark ended dry", "stop bazel server 5001", "remove bazel output"):
        assert f"dry-run: {want}" in out
    env.check(out, (1, 1, 1, 0), ko=1)
    assert ((env.r / "dry.phase").read_text(), base.is_dir()) == ("running", True)
    stop.assert_not_called()


@pytest.mark.parametrize(("used", "want_rc"), [(89, 0), (90, 1)])
def test_disk_threshold_and_help(env: _Env, used: int, want_rc: int) -> None:
    env.r.rmdir()
    disk = SimpleNamespace(total=100, used=used, free=100 - used)
    env.mp.setattr(shutil, "disk_usage", Mock(return_value=disk))
    rc, out, _ = env.run()
    assert rc == want_rc
    env.check(out, (0, 0, 0, 0), disk=used)
    assert "--dry-run" in env.run("--help")[1]


def test_failing_run_and_foreign_owner_isolated(env: _Env) -> None:
    r = env.r
    _, b_bad = env.mk("bad-run")
    _, b_ok = env.mk("good-run")
    _, b_err = env.mk("err-run", "ended")
    (r / "bad-run.pgid").write_text("{corrupt")
    (r / "sym-lock.run.lock").mkdir()
    bad_b = b_ok.parent / ("0" * 32)
    bad_b.mkdir()
    _age(bad_b)
    real_rm = bazel_cache.remove_unused_base

    def flaky(home: Path, b: Path) -> bool:
        if b in {bad_b, b_err}:
            raise OSError(str(b))
        return real_rm(home, b)

    env.mp.setattr(bazel_cache, "remove_unused_base", flaky)
    rc, out, err = env.run()
    assert (rc, "bad-run" in err, str(bad_b) in err, str(b_err) in err) == (
        0, True, True, True,
    )  # fmt: skip
    env.check(out, (1, 0, 1, 4), ko=2)
    assert (b_bad.is_dir(), b_ok.exists()) == (True, False)
    assert (r / "good-run.phase").read_text() == "ended"
    env.mp.setattr(os, "getuid", Mock(return_value=os.getuid() + 1))
    assert "not an owned directory" in env.run()[2]


@pytest.mark.parametrize("darwin", [False, True])
def test_old_idle_base_removed_on_linux_and_macos(env: _Env, *, darwin: bool) -> None:
    root = env.cache_root(darwin=darwin)
    no_pid = env.idle_base(root, "a" * 32)
    dead_pid = env.idle_base(root, "b" * 32, pid="999999999\n")
    rc, out, err = env.run()
    lines = out.splitlines()
    assert (rc, err, no_pid.exists(), dead_pid.exists()) == (0, "", False, False)
    assert f"remove bazel output {no_pid} (idle)" in lines
    assert f"remove bazel output {dead_pid} (idle)" in lines


def test_live_server_and_cmdline_bases_kept(env: _Env) -> None:
    root = env.cache_root()
    live = env.idle_base(root, "1" * 32, pid=f"{os.getpid()}\n")
    eq_base, sp_base = env.idle_base(root, "2" * 32), env.idle_base(root, "3" * 32)
    env.mp.setattr(process_group, "leader_start", Mock(return_value="started"))
    uid = os.getuid()
    env.srvs(
        f"{uid} 4001 1 1 bazel --output_base={eq_base} test //...",
        f"{uid} 4002 1 1 bazel --output_base {sp_base} build //...",
    )
    rc, out, err = env.run()
    lines = out.splitlines()
    assert (rc, err, live.is_dir(), eq_base.is_dir(), sp_base.is_dir()) == (
        0, "", True, True, True,
    )  # fmt: skip
    assert f"keep bazel output {live} (server alive)" in lines
    assert f"keep bazel output {eq_base} (output base in use)" in lines
    assert f"keep bazel output {sp_base} (output base in use)" in lines


def test_young_base_kept(env: _Env) -> None:
    young = env.idle_base(env.cache_root(), "c" * 32, age=3600)
    rc, out, err = env.run()
    assert (rc, err, young.is_dir()) == (0, "", True)
    assert f"keep bazel output {young} (younger than 2d)" in out.splitlines()


def test_install_cache_disk_cache_and_non_hex_names_kept(env: _Env) -> None:
    root = env.cache_root()
    names = (
        "install", "cache", "bazel-disk-cache",
        "A" * 32, "a" * 31, "a" * 33, "g" * 32, "not-hex",
    )  # fmt: skip
    dirs = [env.idle_base(root, n) for n in names] + [
        env.idle_base(root.parent, "bazel-disk-cache")
    ]
    rc, out, err = env.run()
    assert (rc, err) == (0, "")
    assert all(d.is_dir() and str(d) not in out for d in dirs)


def test_unreadable_pid_files_kept(env: _Env) -> None:
    root = env.cache_root()
    no_perm = env.idle_base(root, "d" * 32, pid="12345\n")
    corrupt = env.idle_base(root, "e" * 32, pid="not-a-pid\n")
    neg_pid = env.idle_base(root, "f" * 32, pid="-1\n")
    overflow = env.idle_base(root, "0" * 32, pid=f"{1 << 80}\n")
    locked = no_perm / "server/server.pid.txt"
    locked.chmod(0)
    try:
        rc, out, err = env.run()
    finally:
        locked.chmod(0o600)
    lines = out.splitlines()
    assert (rc, err) == (0, "")
    for base in (no_perm, corrupt, neg_pid, overflow):
        assert base.is_dir()
        assert f"keep bazel output {base} (unreadable pid file)" in lines


def test_dry_run_lists_idle_removed_and_kept_without_deleting(env: _Env) -> None:
    root = env.cache_root()
    old_idle = env.idle_base(root, "a" * 32)
    young = env.idle_base(root, "b" * 32, age=3600)
    rc, out, err = env.run("--dry-run")
    lines = out.splitlines()
    assert (rc, err, old_idle.is_dir(), young.is_dir()) == (0, "", True, True)
    assert f"dry-run: remove bazel output {old_idle} (idle)" in lines
    assert f"dry-run: keep bazel output {young} (younger than 2d)" in lines


def test_min_age_days_config_and_errors(env: _Env) -> None:
    root = env.cache_root()
    env.write_config("[agent]\nbazel_base_min_age_days = 5\n")
    three_d = env.idle_base(root, "a" * 32, age=3 * 86400)
    six_d = env.idle_base(root, "b" * 32, age=6 * 86400)
    rc, out, err = env.run()
    lines = out.splitlines()
    assert (rc, err, three_d.is_dir(), six_d.exists()) == (0, "", True, False)
    assert f"keep bazel output {three_d} (younger than 5d)" in lines
    assert f"remove bazel output {six_d} (idle)" in lines

    env.write_config('[op]\naccount = "example"\n')
    old_idle = env.idle_base(root, "7" * 32)
    rc, out, err = env.run()
    assert (rc, err, old_idle.exists()) == (0, "", False)
    assert f"remove bazel output {old_idle} (idle)" in out.splitlines()

    env.write_config("[agent]\nbazel_base_min_age_days = 0\n")
    rc, _, err = env.run()
    assert rc == 1
    assert "bazel_base_min_age_days must be a positive integer" in err

    env.write_config("[agent\n")
    rc, _, err = env.run()
    assert (rc, "config cannot be read" in err) == (1, True)


def test_permission_error_vanished_process_and_raced_removal(env: _Env) -> None:
    root = env.cache_root()
    other_uid = env.idle_base(root, "4" * 32, pid="4242\n")
    vanished = env.idle_base(root, "5" * 32, pid="4343\n")

    def fake_kill(pid: int, _sig: int) -> None:
        if pid == 4242:
            raise PermissionError

    env.mp.setattr(os, "kill", fake_kill)
    env.mp.setattr(process_group, "leader_start", Mock(return_value=None))
    rc, out, err = env.run()
    lines = out.splitlines()
    assert (rc, err, other_uid.is_dir(), vanished.exists()) == (0, "", True, False)
    assert f"keep bazel output {other_uid} (server alive)" in lines
    assert f"remove bazel output {vanished} (idle)" in lines

    raced = env.idle_base(root, "6" * 32)
    env.mp.setattr(bazel_cache, "remove_unused_base", Mock(return_value=False))
    rc, out, err = env.run()
    assert (rc, err, raced.is_dir()) == (0, "", True)
    assert "remove bazel output" not in out


def test_v2_ended_record_dry_run_reports_removable_checkout(env: _Env) -> None:
    wt = env.h / "Code/github.com/tbhb-dev/example-repo/.worktrees/agent-v2-ended"
    wt.mkdir(parents=True)
    ended = time.time() - 3 * 3600
    row: dict[str, object] = {
        "v": 2,
        "run": "v2-ended",
        "state": "ended",
        "rc": 0,
        "worktree": str(wt),
        "started": ended - 60,
        "ended": ended,
        "bazel_shutdown": "rc=0",
    }
    runfiles.append(env.r, row)
    (env.r / "v2-ended.phase").write_text("ended")
    (env.r / "v2-ended.rc").write_text("0\n")
    env.mp.setattr("tbhbdev.agent.sweep._checkout_state", Mock(return_value="remove"))

    rc, out, err = env.run("--dry-run")

    assert (rc, err, wt.is_dir()) == (0, "", True)
    assert f"dry-run: remove checkout v2-ended ({wt})" in out.splitlines()
    summary = "summary: ended=0 servers_stopped=0 outputs_removed=0 checkouts_removed=1"
    assert summary in out


def test_read_published_head_rejects_invalid_records(env: _Env) -> None:
    sha1, sha256 = "a" * 40, "b" * 64
    (env.r / "ok.branch").write_text("agent/ok\n")
    (env.r / "ok.head").write_text(f"{sha1}\n")
    assert runfiles.read_published_head(env.r, "ok") == sha1

    (env.r / "ok256.branch").write_text("agent/ok256\n")
    (env.r / "ok256.head").write_text(f"{sha256}\n")
    assert runfiles.read_published_head(env.r, "ok256") == sha256

    (env.r / "empty-branch.branch").write_text("  \n")
    (env.r / "empty-branch.head").write_text(f"{sha1}\n")
    assert runfiles.read_published_head(env.r, "empty-branch") is None

    (env.r / "bad-hex.branch").write_text("agent/bad-hex\n")
    for bad in ("a" * 39, "A" * 40, "z" * 40, "a" * 600):
        (env.r / "bad-hex.head").write_text(bad)
        assert runfiles.read_published_head(env.r, "bad-hex") is None

    (env.r / "sym.branch").write_text("agent/sym\n")
    target = env.h / "head-target"
    target.write_text(sha1)
    (env.r / "sym.head").symlink_to(target)
    assert runfiles.read_published_head(env.r, "sym") is None

    real_getuid = os.getuid
    env.mp.setattr(os, "getuid", lambda: real_getuid() + 1)
    assert runfiles.read_published_head(env.r, "ok") is None
