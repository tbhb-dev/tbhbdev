# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Exercise `session-archive fetch` against a temporary host state."""

import hashlib
import json
import shutil
import stat
lazy from pathlib import Path

import httpx2
import pytest

from tbhbdev.session_archive import fetch, upload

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


def test_a_run_in_afakt_is_marked_unsupported(
    host: Host, capsys: pytest.CaptureFixture[str]
) -> None:
    host.record("run-a", "claude", afakt=True)
    host.record("run-b", "codex")
    assert run_fetch() == 0
    manifest = host.manifest("run-a")
    assert (manifest["harness"], manifest["status"]) == ("claude", "unsupported")
    assert capsys.readouterr().err == "session-archive: run-b: no session files yet\n"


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


LOKI = "http://loki.invalid"
S3_ENDPOINT = "http://s3.invalid"
_REAL_CLIENT = httpx2.Client


class FixtureBucket:
    """In-memory S3-compatible bucket enforcing If-None-Match: *."""

    def __init__(
        self, *, refuse_repeat: bool = True, fail_key: str | None = None
    ) -> None:
        self.refuse_repeat = refuse_repeat
        self.fail_key = fail_key
        self.objects: dict[tuple[str, str], bytes] = {}
        self.puts: list[tuple[str, str, dict[str, str]]] = []
        self.loki_payloads: list[dict[str, object]] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if str(request.url).startswith(LOKI):
            self.loki_payloads.append(json.loads(request.content.decode()))
            return httpx2.Response(204)
        parts = request.url.path.lstrip("/").split("/", 1)
        bucket, key = parts[0], parts[1]
        headers = {k.lower(): v for k, v in request.headers.items()}
        self.puts.append((bucket, key, headers))
        if self.fail_key is not None and key == self.fail_key:
            return httpx2.Response(500)
        if (
            self.refuse_repeat
            and headers.get("if-none-match") == "*"
            and (bucket, key) in self.objects
        ):
            return httpx2.Response(412)
        self.objects[(bucket, key)] = request.content
        return httpx2.Response(200)


def _mock_bucket(
    monkeypatch: pytest.MonkeyPatch,
    *,
    refuse_repeat: bool = True,
    fail_key: str | None = None,
) -> FixtureBucket:
    bucket = FixtureBucket(refuse_repeat=refuse_repeat, fail_key=fail_key)

    def _client(**_kw: object) -> httpx2.Client:
        return _REAL_CLIENT(transport=httpx2.MockTransport(bucket.handle))

    monkeypatch.setattr(httpx2, "Client", _client)
    return bucket


def _write_run(
    state: Path, run: str, content: bytes = b"data\n", *, status: str = "copied"
) -> None:
    run_dir = state / "tbhbdev/sessions/raw" / run
    run_dir.mkdir(parents=True, exist_ok=True)
    files: list[dict[str, object]] = []
    if status == "copied":
        name = f"{SESSION}.jsonl"
        (run_dir / name).write_bytes(content)
        digest = hashlib.sha256(content).hexdigest()
        files.append({"name": name, "size": len(content), "sha256": digest})
    manifest = {
        "run": run,
        "harness": "agy" if status == "unsupported" else "claude",
        "status": status,
        "files": files,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")


def _h16(value: str | bytes) -> str:
    raw = value.encode() if isinstance(value, str) else value
    return hashlib.sha256(raw).hexdigest()[:16]


def _run_upload(*extra: str) -> int:
    args = ["upload", "--endpoint", S3_ENDPOINT, "--bucket", "sessions", *extra]
    return fetch.main(args, "sa")


def test_upload_writes_session_then_session_index_then_launch_index(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_LOKI_URL", LOKI)
    content = b"secret transcript line\n"
    _write_run(host.state, "run-a", content)
    bucket = _mock_bucket(monkeypatch)
    assert _run_upload() == 0

    s_hash = _h16(SESSION)
    l_hash = _h16(f"run-a\n{hashlib.sha256(content).hexdigest()}")
    s_key = f"claude/{s_hash}/{_h16(content)}.jsonl"
    si_key = f"index/session/claude/{s_hash}.json"
    li_key = f"index/launch/{l_hash}.json"
    expected_keys = [upload.GUARD_KEY, upload.GUARD_KEY, s_key, si_key, li_key]
    assert [k for _, k, _ in bucket.puts] == expected_keys
    assert all(h.get("if-none-match") == "*" for _, _, h in bucket.puts)
    assert bucket.objects[("sessions", s_key)] == content
    assert json.loads(bucket.objects[("sessions", si_key)])["session_hash"] == s_hash
    li_doc = json.loads(bucket.objects[("sessions", li_key)])
    assert li_doc["session_hashes"] == [s_hash]

    loki_raw = json.dumps(bucket.loki_payloads[0])
    assert "secret transcript line" not in loki_raw
    assert SESSION not in loki_raw
    raw = bucket.loki_payloads[0]["streams"][0]["values"][0][1]  # type: ignore[index]
    entry = json.loads(raw)
    assert (entry["created"], entry["refused_repeat"], entry["stored"]) == (3, 0, 3)
    assert entry["keys"] == [s_key, si_key, li_key]


def test_refused_repeat_put_counts_as_stored(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("TBHBDEV_LOKI_URL", LOKI)
    _write_run(host.state, "run-a", b"claude line\n")
    bucket = _mock_bucket(monkeypatch)
    assert _run_upload() == 0
    assert _run_upload() == 0
    stream = bucket.loki_payloads[1]["streams"][0]  # type: ignore[index]
    entry = json.loads(stream["values"][0][1])
    assert (entry["created"], entry["refused_repeat"], entry["stored"]) == (0, 3, 3)


def test_guard_unmet_does_not_upload(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    _write_run(host.state, "run-a")
    bucket = _mock_bucket(monkeypatch, refuse_repeat=False)
    assert _run_upload() == 1
    assert [k for _, k, _ in bucket.puts] == [upload.GUARD_KEY, upload.GUARD_KEY]
    assert list(bucket.objects) == [("sessions", upload.GUARD_KEY)]
    _mock_bucket(monkeypatch, fail_key=upload.GUARD_KEY)
    assert _run_upload() == 1


def test_unconfigured_or_skipped_or_failed_upload(
    host: Host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _mock_bucket(monkeypatch)
    assert _run_upload() == 0
    _write_run(host.state, "run-a")
    assert fetch.main(["upload"], "tbhbdev session-archive") == 1
    assert _run_upload("--credentials-file", str(tmp_path / "no.json")) == 1

    s_key = f"claude/{_h16(SESSION)}/{_h16(b'data\n')}.jsonl"
    bucket = _mock_bucket(monkeypatch, fail_key=s_key)
    assert _run_upload() == 1
    assert [k for _, k, _ in bucket.puts] == [upload.GUARD_KEY, upload.GUARD_KEY, s_key]

    _mock_bucket(monkeypatch)
    (host.raw / "run-a/manifest.json").write_text(
        '{"run":"r","harness":"c","status":"copied",'
        '"files":[{"name":"x","size":1,"sha256":"0"}]}'
    )
    assert _run_upload() == 1

    (host.raw / "stray").mkdir()
    _write_run(host.state, "run-a", status="unsupported")
    creds = tmp_path / "creds.json"
    creds.write_text('{"access_key": "AKIA", "secret_key": "sec"}', encoding="utf-8")
    bucket2 = _mock_bucket(monkeypatch)
    assert _run_upload("--credentials-file", str(creds)) == 0
    assert [k for _, k, _ in bucket2.puts] == [upload.GUARD_KEY, upload.GUARD_KEY]
    for _, _, hdrs in bucket2.puts:
        assert hdrs["authorization"].startswith("AWS4-HMAC-SHA256 ")
        assert {"x-amz-date", "x-amz-content-sha256"} <= set(hdrs)


def test_reused_run_name_with_different_files_gets_distinct_launch_index(
    host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    bucket = _mock_bucket(monkeypatch)
    _write_run(host.state, "run-a", b"first\n")
    assert _run_upload() == 0
    shutil.rmtree(host.raw / "run-a")
    _write_run(host.state, "run-a", b"second\n")
    assert _run_upload() == 0

    launch_keys = [k for _, k in bucket.objects if k.startswith("index/launch/")]
    digest = hashlib.sha256(b"second\n").hexdigest()
    key = f"index/launch/{_h16(f'run-a\n{digest}')}.json"
    assert len(launch_keys) == 2
    assert key in launch_keys
    doc = json.loads(bucket.objects[("sessions", key)])
    assert [f["sha256"] for f in doc["files"]] == [digest]
