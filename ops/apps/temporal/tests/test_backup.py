import hashlib
import os
import re
import stat
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

APP_DIR = Path(__file__).parents[1]
BACKUP = APP_DIR / "backup" / "backup.py"
APP_PASSWORD = "app-password-placeholder"
SUPERUSER_PASSWORD = "superuser-password-placeholder"
PASSPHRASE = "passphrase-placeholder"

# Records every argument, then prints a marker naming the dump it was asked for.
FAKE_DOCKER = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_DOCKER_LOG"
case "$*" in
*"--roles-only"*) name=roles ;;
*" -d temporal_visibility "*) name=temporal_visibility ;;
*" -d temporal "*) name=temporal ;;
esac
if [ "${FAKE_DOCKER_FAIL:-}" = "$name" ]; then
  echo "pg_dump: error: connection failed" >&2
  exit 1
fi
printf 'dump of %s\\n' "$name"
"""


@pytest.fixture
def fake_docker(tmp_path: Path) -> Path:
    docker = tmp_path / "docker"
    docker.write_text(FAKE_DOCKER)
    docker.chmod(docker.stat().st_mode | stat.S_IXUSR)
    return docker


def _write_secret(path: Path, value: str) -> Path:
    path.write_text(value + "\n")
    path.chmod(0o600)
    return path


def _run_backup(
    tmp_path: Path, docker: Path, fail: str = ""
) -> subprocess.CompletedProcess[str]:
    destination = tmp_path / "out"
    destination.mkdir(exist_ok=True)
    return subprocess.run(
        [
            sys.executable,
            str(BACKUP),
            "--destination",
            str(destination),
            "--passphrase-file",
            str(_write_secret(tmp_path / "passphrase", PASSPHRASE)),
            "--app-password-file",
            str(_write_secret(tmp_path / "app", APP_PASSWORD)),
            "--superuser-password-file",
            str(_write_secret(tmp_path / "super", SUPERUSER_PASSWORD)),
            "--docker",
            str(docker),
        ],
        capture_output=True,
        text=True,
        check=False,
        env={
            "PATH": os.environ["PATH"],
            "FAKE_DOCKER_LOG": str(tmp_path / "docker.log"),
            "FAKE_DOCKER_FAIL": fail,
        },
    )


def test_dumps_both_databases_and_roles_with_checksums(
    tmp_path: Path, fake_docker: Path
) -> None:
    result = _run_backup(tmp_path, fake_docker)

    assert result.returncode == 0, result.stderr
    names = sorted(path.name for path in (tmp_path / "out").iterdir())
    pattern = r"(roles\.sql|temporal(_visibility)?\.dump)-\d{8}T\d{12}Z\.enc"
    encrypted = [name for name in names if re.fullmatch(pattern, name)]
    assert [name.split("-")[0] for name in encrypted] == [
        "roles.sql",
        "temporal.dump",
        "temporal_visibility.dump",
    ]
    assert names == sorted([*encrypted, *(f"{name}.sha256" for name in encrypted)])


def test_files_are_encrypted_with_the_passphrase_and_checksummed(
    tmp_path: Path, fake_docker: Path
) -> None:
    _run_backup(tmp_path, fake_docker)

    for path in (tmp_path / "out").glob("*.enc"):
        assert b"dump of" not in path.read_bytes()
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        checksum = path.with_suffix(path.suffix + ".sha256")
        assert checksum.read_text() == f"{digest}  {path.name}\n"
        plain = subprocess.run(
            [
                "openssl",
                "enc",
                "-d",
                "-aes-256-cbc",
                "-pbkdf2",
                "-in",
                str(path),
                "-pass",
                f"file:{tmp_path / 'passphrase'}",
            ],
            capture_output=True,
            text=True,
            check=True,
        )
        assert plain.stdout.startswith("dump of ")


def test_passwords_never_appear_in_arguments_or_output(
    tmp_path: Path, fake_docker: Path
) -> None:
    result = _run_backup(tmp_path, fake_docker)

    seen = (tmp_path / "docker.log").read_text() + result.stdout + result.stderr
    for secret in (APP_PASSWORD, SUPERUSER_PASSWORD, PASSPHRASE):
        assert secret not in seen
    assert "-U temporal\n" in seen
    assert "-U postgres\n" in seen


def test_every_dump_container_has_no_log_driver_and_a_memory_cap(
    tmp_path: Path, fake_docker: Path
) -> None:
    result = _run_backup(tmp_path, fake_docker)

    assert result.returncode == 0, result.stderr
    calls = (tmp_path / "docker.log").read_text().splitlines()
    assert len(calls) == 3
    for call in calls:
        options = call.split(" postgres:16@", maxsplit=1)[0]
        assert "--log-driver none" in options
        assert "--memory 256m" in options


@pytest.mark.parametrize("failing", ["temporal", "temporal_visibility", "roles"])
def test_a_failed_dump_leaves_no_output(
    tmp_path: Path, fake_docker: Path, failing: str
) -> None:
    result = _run_backup(tmp_path, fake_docker, fail=failing)

    assert result.returncode == 1
    assert "connection failed" in result.stderr
    assert list((tmp_path / "out").iterdir()) == []


def test_image_matches_the_compose_postgres_image() -> None:
    compose = yaml.safe_load((APP_DIR / "compose.yaml").read_text())
    source = BACKUP.read_text()
    assert f'"{compose["services"]["postgres"]["image"]}"' in source
