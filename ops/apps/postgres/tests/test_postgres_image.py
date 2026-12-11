# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Unit tests for the shared Postgres image definition and build scripts."""

import os
import re
import stat
import subprocess
from pathlib import Path

import pytest

APP = Path(__file__).parents[1]
DOCKERFILE = APP / "Dockerfile"
BUILD_SCRIPT = APP / "build.sh"
VERIFY_SCRIPT = APP / "verify.sh"


def test_dockerfile_pins_postgres_19_and_extensions() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    builder, runtime = re.findall(r"^FROM (\S+)", text, re.MULTILINE)
    assert re.fullmatch(r"postgres:19@sha256:[0-9a-f]{64}", builder)
    assert runtime == builder
    assert "postgresql-server-dev-19" in text
    assert "--branch PG19/v1.8.0-rc0 https://github.com/apache/age.git" in text
    assert "https://github.com/timescale/pg_textsearch.git" in text
    assert "pgbackrest" in text
    assert "shared_preload_libraries = 'age,pg_textsearch'" in text


def test_dockerfile_runs_as_999_and_records_source_commit() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "ARG SOURCE_COMMIT=" in text
    assert 'org.opencontainers.image.revision="${SOURCE_COMMIT}"' in text
    assert "chown -R 999:999" in text
    user_lines = [
        line.strip() for line in text.splitlines() if line.strip().startswith("USER ")
    ]
    assert user_lines == ["USER 999:999"]


@pytest.mark.parametrize(
    ("args", "image_tag"),
    [([], "shared-postgres:19"), (["shared-postgres:test"], "shared-postgres:test")],
)
def test_build_script_tags_and_logs_the_built_image(
    tmp_path: Path, args: list[str], image_tag: str
) -> None:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker_log = tmp_path / "docker.log"

    fake_git = bin_dir / "git"
    fake_git.write_text(
        "#!/usr/bin/env bash\necho 'deadbeef1234567890deadbeef1234567890abcd'\n",
        encoding="utf-8",
    )
    fake_git.chmod(fake_git.stat().st_mode | stat.S_IEXEC)

    fake_docker = bin_dir / "docker"
    fake_docker.write_text(
        "#!/usr/bin/env bash\n"
        f"printf '%s\\n' \"$*\" >> {str(docker_log)!r}\n"
        "if [[ \"$1\" == 'image' && \"$2\" == 'inspect' ]]; then\n"
        "  echo 'sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef'\n"
        "fi\n",
        encoding="utf-8",
    )
    fake_docker.chmod(fake_docker.stat().st_mode | stat.S_IEXEC)

    env = os.environ.copy()
    env["PATH"] = f"{bin_dir}:{env['PATH']}"
    env.pop("SOURCE_COMMIT", None)

    result = subprocess.run(
        [str(BUILD_SCRIPT), *args],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )

    assert "source_commit=deadbeef1234567890deadbeef1234567890abcd" in result.stdout
    assert (
        "image_digest=sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
        in result.stdout
    )
    docker_calls = docker_log.read_text(encoding="utf-8").splitlines()
    assert docker_calls == [
        (
            "build --build-arg SOURCE_COMMIT=deadbeef1234567890deadbeef1234567890abcd "
            f"--tag {image_tag} -"
        ),
        f"image inspect --format {{{{.Id}}}} {image_tag}",
    ]


def test_verify_script_checks_hardening_extensions_and_pgbackrest() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "--cap-drop=ALL" in text
    assert "--security-opt=no-new-privileges:true" in text
    assert "--user 999:999" in text
    assert "CREATE EXTENSION IF NOT EXISTS age" in text
    assert "CREATE EXTENSION IF NOT EXISTS pg_textsearch" in text
    assert "pgbackrest version" in text
