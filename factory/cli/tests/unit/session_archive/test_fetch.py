# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise `session-archive fetch` against a temporary host state."""

import hashlib
import json
import stat
lazy from pathlib import Path

import pytest

from tbhbdev.session_archive import fetch

THREAD = "0192f3a1-7b2c-7d4e-8f10-a1b2c3d4e5f6"
SESSION = "6e1f0a52-3c4d-4b8e-9a7f-0123456789ab"
DISK_FULL = "disk full"
WORKTREE = "/home/agent/code/repo/.worktrees/agent-run-a"


class Host:
    def __init__(self, root: Path) -> None:
        self.home = root / "home"
        self.state = root / "state"
        self.runs = self.state / "tbhbdev" / "agent-runs"
        self.raw = self.state / "tbhbdev" / "sessions" / "raw"
        self.runs.mkdir(parents=True)

    def record(self, run: str, harness: str, **fields: object) -> None:
        entry = {
            "run": run,
            "harness": harness,
            "state": "ended",
            "worktree": WORKTREE,
        } | fields
        with (self.runs / "index.jsonl").open("a") as index:
            index.write(json.dumps(entry) + "\n")

    def codex(self, run: str, name: str, text: str = "codex\n") -> Path:
        path = self.state / "tbhbdev/sessions/kept" / run / "codex" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def claude(self, name: str, text: str = "claude\n") -> Path:
        mangled = "".join(c if c.isalnum() else "-" for c in WORKTREE)
        path = self.home / ".claude" / "projects" / mangled / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def manifest(self, run: str) -> dict[str, object]:
        found: dict[str, object] = json.loads(
            (self.raw / run / "manifest.json").read_text()
        )
        return found


@pytest.fixture
def host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Host:
    made = Host(tmp_path)
    monkeypatch.setenv("HOME", str(made.home))
    monkeypatch.setenv("XDG_STATE_HOME", str(made.state))
    return made


def run_fetch() -> int:
    return fetch.main(["fetch"], "tbhbdev session-archive")


def test_files_are_copied_to_an_owner_only_run_directory(host: Host) -> None:
    host.record("run-a", "claude")
    host.record("run-b", "codex")
    rollout = f"rollout-2026-11-29T01-02-03-{THREAD}.jsonl"
    host.claude(f"{SESSION}.jsonl", "claude text\n").chmod(0o644)
    host.codex("run-b", rollout, "codex text\n")
    assert run_fetch() == 0
    assert (host.raw / "run-a" / f"{SESSION}.jsonl").read_text() == "claude text\n"
    assert (host.raw / "run-b" / rollout).read_text() == "codex text\n"
    for path in (host.raw, host.raw / "run-a"):
        assert stat.S_IMODE(path.stat().st_mode) == 0o700
    for path in (
        host.raw / "run-a" / f"{SESSION}.jsonl",
        host.raw / "run-a" / "manifest.json",
    ):
        assert stat.S_IMODE(path.stat().st_mode) == 0o600


def test_the_manifest_lists_run_harness_sessions_and_file_digests(host: Host) -> None:
    host.record("run-b", "codex")
    rollout = f"rollout-2026-11-29T01-02-03-{THREAD}.jsonl.zst"
    host.codex("run-b", rollout, "codex text\n")
    assert run_fetch() == 0
    digest = hashlib.sha256(b"codex text\n").hexdigest()
    assert host.manifest("run-b") == {
        "run": "run-b",
        "harness": "codex",
        "status": "copied",
        "session_ids": [THREAD],
        "files": [{"name": rollout, "size": 11, "sha256": digest}],
    }


def test_links_and_files_that_are_not_sessions_are_refused(
    host: Host, tmp_path: Path
) -> None:
    host.record("run-a", "claude")
    directory = host.claude(f"{SESSION}.jsonl").parent
    host.claude(".credentials.json", "secret\n")
    host.claude("settings.json", "{}\n")
    secret = tmp_path / "secret.txt"
    secret.write_text("secret\n")
    (directory / f"{THREAD}.jsonl").symlink_to(secret)
    assert run_fetch() == 0
    names = sorted(path.name for path in (host.raw / "run-a").iterdir())
    assert names == [f"{SESSION}.jsonl", "manifest.json"]


def test_a_linked_session_directory_is_not_followed(host: Host, tmp_path: Path) -> None:
    host.record("run-b", "codex")
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / f"rollout-x-{THREAD}.jsonl").write_text("outside\n")
    kept = host.state / "tbhbdev/sessions/kept/run-b"
    kept.mkdir(parents=True)
    (kept / "codex").symlink_to(outside)
    assert run_fetch() == 0
    assert not (host.raw / "run-b" / "manifest.json").exists()


def test_a_failed_copy_leaves_no_manifest_and_the_next_pass_retries(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    host.record("run-a", "claude")
    host.claude(f"{SESSION}.jsonl")
    host.claude(f"{THREAD}.jsonl")
    copy = fetch.keep.copy_file
    calls = []

    def flaky(source: Path, destination: Path) -> None:
        calls.append(source.name)
        if len(calls) == 2:
            raise OSError(DISK_FULL)
        copy(source, destination)

    monkeypatch.setattr(fetch.keep, "copy_file", flaky)
    assert run_fetch() == 1
    assert not (host.raw / "run-a" / "manifest.json").exists()
    monkeypatch.setattr(fetch.keep, "copy_file", copy)
    assert run_fetch() == 0
    files = host.manifest("run-a")["files"]
    assert isinstance(files, list)
    assert len(files) == 2


def test_a_run_with_a_manifest_is_skipped_and_nothing_is_deleted(host: Host) -> None:
    host.record("run-a", "claude")
    source = host.claude(f"{SESSION}.jsonl", "first\n")
    assert run_fetch() == 0
    source.write_text("second\n")
    (host.raw / "run-a" / "stale.txt").write_text("kept\n")
    assert run_fetch() == 0
    assert (host.raw / "run-a" / f"{SESSION}.jsonl").read_text() == "first\n"
    assert (host.raw / "run-a" / "stale.txt").exists()
    assert source.exists()


def test_agy_runs_are_marked_unsupported_and_running_runs_are_left(host: Host) -> None:
    host.record("run-g", "agy")
    host.record("run-c", "claude", state="running")
    host.claude(f"{SESSION}.jsonl")
    assert run_fetch() == 0
    assert host.manifest("run-g") == {
        "run": "run-g",
        "harness": "agy",
        "status": "unsupported",
        "session_ids": [],
        "files": [],
    }
    assert not (host.raw / "run-c").exists()


def test_a_run_without_session_files_gets_no_manifest(host: Host) -> None:
    host.record("run-a", "claude")
    assert run_fetch() == 0
    assert not (host.raw / "run-a" / "manifest.json").exists()


def test_a_host_without_runs_is_a_no_op(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    assert run_fetch() == 0
    assert not (tmp_path / "state").exists()
