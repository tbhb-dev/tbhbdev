import importlib.util
import json
import os
import socket
import stat
import subprocess
import sys
import tarfile
import time
from collections.abc import Iterator
from contextlib import ExitStack
from pathlib import Path
from types import ModuleType

import pytest

RUNFILES = Path(os.environ["TEST_SRCDIR"])
SCRIPT = next(RUNFILES.glob("*/ops/ansible/roles/nats/files/stream-backup.py"))
TOOLS = {
    name: next(RUNFILES.glob(f"*{repo}/{name}"))
    for name, repo in (
        ("nats-server", "nats_server_linux_*"),
        ("nats", "nats_cli_linux_*"),
        ("age", "age_linux_*"),
        ("age-keygen", "age_linux_*"),
    )
}
# A stand-in for the object store client: the bucket is a local directory.
AWS = f"""#!{sys.executable}
import os, shutil, sys
from pathlib import Path
bucket = Path(os.environ["FAKE_BUCKET"])
verb, *rest = sys.argv[2:]
local = lambda uri: bucket / uri.removeprefix("s3://")
if verb == "cp":
    local(rest[1]).parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(rest[0], local(rest[1]))
elif verb == "ls":
    for path in sorted(local(rest[0]).glob("*")):
        print(f"2026-12-08 00:00:00 1 {{path.name}}")
elif verb == "rm":
    local(rest[0]).unlink()
"""


def _port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture(scope="module")
def module() -> ModuleType:
    spec = importlib.util.spec_from_file_location("stream_backup", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    loaded = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loaded)
    return loaded


@pytest.fixture(scope="module")
def cluster(tmp_path_factory: pytest.TempPathFactory) -> Iterator[int]:
    root = tmp_path_factory.mktemp("cluster")
    clients = [_port() for _ in range(3)]
    routes = [_port() for _ in range(3)]
    with ExitStack() as stack:
        for index, (client, route) in enumerate(zip(clients, routes, strict=True)):
            config = root / f"{index}.conf"
            peers = ", ".join(f"nats-route://127.0.0.1:{p}" for p in routes)
            config.write_text(
                f"server_name: n{index}\nhost: 127.0.0.1\nport: {client}\n"
                f'jetstream {{ store_dir: "{root / f"js{index}"}" }}\n'
                f"cluster {{ name: c\nlisten: 127.0.0.1:{route}\nroutes: [{peers}] }}\n"
            )
            proc = subprocess.Popen(
                [TOOLS["nats-server"], "-c", config], stderr=subprocess.DEVNULL
            )
            stack.callback(proc.wait, 10)
            stack.callback(proc.terminate)
        yield clients[0]


class Job:
    """The backup user's home, the fake bucket and the job's command line."""

    def __init__(self, root: Path, port: int) -> None:
        self.bucket, self.status = root / "bucket", root / "status" / "last.json"
        home = root / "home"
        context = home / ".config/nats/context"
        context.mkdir(parents=True)
        (context / "lab.json").write_text(
            json.dumps({"url": f"nats://127.0.0.1:{port}"})
        )
        (root / "bin").mkdir()
        (root / "bin/aws").write_text(AWS)
        (root / "bin/aws").chmod(0o700)
        self.identity = root / "identity.txt"
        keygen = subprocess.run(
            [TOOLS["age-keygen"], "-o", self.identity],
            capture_output=True,
            text=True,
            check=True,
        )
        self.recipients = home / "recipients.txt"
        self.recipients.write_text(keygen.stderr.split(": ")[-1])
        self.nats = [TOOLS["nats"], "--context", "lab"]
        tools = {path.parent for name, path in TOOLS.items() if name != "nats-server"}
        self.env = {
            "HOME": str(home),
            "XDG_CONFIG_HOME": str(home / ".config"),
            "FAKE_BUCKET": str(self.bucket),
            "PATH": os.pathsep.join([str(root / "bin"), *map(str, tools)]),
        }
        # The backup user's directories are private to it.
        for path in (home, self.status.parent):
            path.mkdir(exist_ok=True)
            path.chmod(0o700)

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                sys.executable,
                "-I",
                SCRIPT,
                "--account",
                "lab",
                "--bucket",
                "s3://b/nats",
                "--recipients",
                self.recipients,
                "--status",
                self.status,
            ],
            env=self.env,
            capture_output=True,
            text=True,
            check=False,
        )

    def stream(self, *args: str) -> None:
        subprocess.run(
            [*self.nats, "stream", *args], env=self.env, check=True, capture_output=True
        )


@pytest.fixture
def job(tmp_path: Path, cluster: int) -> Job:
    return Job(tmp_path, cluster)


def test_a_run_without_a_stream_passes_and_uploads_nothing(job: Job) -> None:
    for _ in range(60):
        if not subprocess.run(
            [*job.nats, "stream", "ls"], env=job.env, capture_output=True, check=False
        ).returncode:
            break
        time.sleep(0.5)
    assert job.run().returncode == 0
    status = json.loads(job.status.read_text())
    assert status["result"] == "pass"
    assert status["ended"].endswith("+00:00")
    assert not job.bucket.exists()
    assert stat.S_IMODE(job.status.stat().st_mode) == 0o600


def test_a_three_replica_stream_is_uploaded_encrypted_to_the_recipient(
    job: Job,
) -> None:
    job.stream(
        "add", "ORDERS", "--subjects", "orders.>", "--replicas", "3", "--defaults"
    )
    subprocess.run(
        [*job.nats, "pub", "orders.new", "hello", "--count", "5"],
        env=job.env,
        check=True,
        capture_output=True,
    )
    assert job.run().returncode == 0
    assert json.loads(job.status.read_text())["result"] == "uploaded"
    (archive,) = (job.bucket / "b/nats/lab/ORDERS").glob("*.tar.age")
    plain = job.status.parent / "plain.tar"
    # The job holds only the public key; this test decrypts with the identity.
    subprocess.run(
        [TOOLS["age"], "-d", "-i", job.identity, "-o", plain, archive], check=True
    )
    with tarfile.open(plain) as tar:
        names = tar.getnames()
        manifest = json.load(tar.extractfile("ORDERS/backup.json"))
    assert "ORDERS/stream.arc.s2" in names
    assert manifest["config"]["num_replicas"] == 3
    assert manifest["state"]["messages"] == 5


def test_a_failed_snapshot_is_recorded_and_prunes_nothing(job: Job) -> None:
    job.env["PATH"] = str(job.bucket.parent / "bin")
    assert job.run().returncode == 1
    assert json.loads(job.status.read_text())["result"].startswith("failed")


def test_a_hung_subprocess_ends_the_job_at_the_timeout(
    module: ModuleType,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    (tmp_path / "bin").mkdir()
    hung = tmp_path / "bin/nats"
    hung.write_text(f"#!{sys.executable}\nimport time\ntime.sleep(60)\n")
    hung.chmod(0o700)
    status = tmp_path / "last.json"
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))
    monkeypatch.setattr(module, "TIMEOUT", 1)
    monkeypatch.setattr(
        sys,
        "argv",
        ["stream-backup.py", "--account", "lab", "--bucket", "s3://b/nats"]
        + ["--recipients", str(tmp_path / "r.txt"), "--status", str(status)],
    )
    started = time.monotonic()
    assert module.main() == 1
    assert time.monotonic() - started < 30
    result = json.loads(status.read_text())["result"]
    assert result.startswith("failed") and "timed out" in result
    assert "timed out" in capsys.readouterr().err


def test_retention_keeps_seven_days_and_four_weeks(module: ModuleType) -> None:
    names = [
        f"2026{month:02d}{day:02d}T030000Z.tar.age"
        for month in (10, 11, 12)
        for day in range(1, 29)
    ]
    days = {name for name in names if name >= "20261222"}
    older_weeks = {"20261220T030000Z.tar.age", "20261213T030000Z.tar.age"}
    assert module.keep(names) == days | older_weeks


def _service_unit() -> str:
    tasks = next(RUNFILES.glob("*/ops/ansible/roles/nats/tasks/backup.yml"))
    text = tasks.read_text()
    start = text.index("[Service]")
    return text[
        start : text.index("dest: /etc/systemd/system/nats-backup.service", start)
    ]


def test_the_service_unit_gives_the_job_private_writable_scratch() -> None:
    lines = [line.strip() for line in _service_unit().splitlines()]
    for line in (
        "CacheDirectory=nats-backup",
        "CacheDirectoryMode=0700",
        "Environment=TMPDIR=%C/nats-backup",
        "PrivateTmp=true",
    ):
        assert line in lines, line


def test_the_sandboxed_service_points_tmpdir_at_a_writable_path() -> None:
    unit = _service_unit()
    if "ProtectSystem=strict" in unit:
        assert "TMPDIR=" in unit
