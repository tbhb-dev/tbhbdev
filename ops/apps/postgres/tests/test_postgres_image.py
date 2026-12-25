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
    builder, rust_builder, runtime = re.findall(
        r"^FROM \$\{POSTGRES_UPSTREAM\}/library/(postgres:\S+)", text, re.MULTILINE
    )
    assert re.fullmatch(r"postgres:19@sha256:[0-9a-f]{64}", builder)
    assert rust_builder == builder
    assert runtime == builder
    assert "postgresql-server-dev-19" in text
    assert "postgresql-server-dev-17" not in text
    assert "pgbackrest" in text
    assert "shared_preload_libraries = 'pg_textsearch'" in text


def test_server_and_restore_drill_preload_only_pg_textsearch() -> None:
    # AGE 1.8.0 leaks a lock when it's loaded: tbhb-dev/tbhbdev#4342.
    for name in ("compose.yaml", "backup/restore-drill.sh"):
        text = (APP / name).read_text(encoding="utf-8")
        assert re.findall(r"shared_preload_libraries=([\w,]+)", text) == [
            "pg_textsearch"
        ], name


def test_dockerfile_pins_each_extension_to_a_version_and_commit() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "postgresql-19-pgvector=1.0.0-1.pgdg13+1" in text
    assert (
        "--branch PG19/v1.8.0-rc0 https://github.com/apache/age.git /usr/src/age"
        in text
    )
    assert (
        'test "$(git -C /usr/src/age rev-parse HEAD)" = '
        "d03d1cb07aab5919bb6b6019863143d0e46db024" in text
    )
    assert (
        "--branch v1.6.1 https://github.com/timescale/pg_textsearch.git "
        "/usr/src/pg_textsearch" in text
    )
    assert (
        'test "$(git -C /usr/src/pg_textsearch rev-parse HEAD)" = '
        "857aa8e74cee744a7893a19d67281517011c64f8" in text
    )


def test_dockerfile_pins_pgvectorscale_commit_and_cargo_pgrx() -> None:
    text = DOCKERFILE.read_text(encoding="utf-8")
    assert "cargo install --locked cargo-pgrx --version 0.19.5" in text
    assert "--features pg19,build_parallel" in text
    assert re.search(
        r"^FROM \$\{POSTGRES_UPSTREAM\}/library/rust:1\.96-trixie@sha256:[0-9a-f]{64} AS rust$",
        text,
        re.MULTILINE,
    )
    assert text.count("COPY --from=rust ") == 2
    assert "clang" in text
    assert "libclang-dev" in text
    assert "https://github.com/timescale/pgvectorscale.git" in text
    assert "fetch --depth 1 origin refs/pull/287/head" in text
    assert (
        'test "$(git -C /usr/src/pgvectorscale rev-parse HEAD)" = '
        "4791a678df8104e53c622c8833aefc8f0042948a" in text
    )
    assert "COPY --from=vectorscale-builder /out/usr/ /usr/" in text
    assert "vectorscale" not in text.split("shared_preload_libraries")[1]


def test_no_file_in_the_app_names_the_17_image() -> None:
    files = [
        p
        for p in APP.rglob("*")
        if p.is_file() and "tests" not in p.relative_to(APP).parts
    ]
    assert files
    assert [
        p for p in files if "shared-postgres:17" in p.read_text(errors="replace")
    ] == []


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
    env["REGISTRY_CACHE_HOST"] = "registry.example.invalid"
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
            "--build-arg POSTGRES_UPSTREAM=registry.example.invalid/cache/dockerhub "
            f"--tag {image_tag} -"
        ),
        f"image inspect --format {{{{.Id}}}} {image_tag}",
    ]


def test_verify_script_checks_hardening_provisioning_and_pgbackrest() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert "--cap-drop=ALL" in text
    assert "--security-opt=no-new-privileges:true" in text
    assert "--user 999:999" in text
    assert "provision.sh" in text
    assert "pg_database" in text
    assert "pg_authid" in text
    assert "CREATE TABLE" in text
    assert "has_table_privilege" in text
    assert "pgbackrest version" in text
    assert "restore-drill-smoke.sh" in text
    assert "pgbackrest-smoke.sh" in text
    assert "pg_up 1" in text


def test_verify_script_starts_every_container_on_runc() -> None:
    # A gVisor default runtime breaks Docker's embedded DNS, so each
    # `docker run` must pick runc, as compose.yaml does.
    text = VERIFY_SCRIPT.read_text(encoding="utf-8").replace("\\\n", " ")
    runs = [line for line in text.splitlines() if re.search(r"\bdocker run\b", line)]
    assert len(runs) == 3
    for line in runs:
        assert "--runtime runc" in line, line


def test_verify_script_proves_each_extension_with_a_query_and_no_load() -> None:
    text = VERIFY_SCRIPT.read_text(encoding="utf-8")
    assert not re.search(r"^\s*LOAD\b", text, re.MULTILINE)
    assert "shared_preload_libraries=" in text
    assert '"${image_tag}" postgres -c "${preload}"' in text
    for statement in (
        "CREATE EXTENSION vector VERSION '1.0.0';",
        "CREATE EXTENSION pg_textsearch VERSION '1.6.1';",
        "CREATE EXTENSION vectorscale VERSION '0.9.2-dev';",
        "USING diskann (embedding vector_cosine_ops)",
        "ORDER BY embedding <=> '[0.5,0.5,0.5]' LIMIT 5",
        "USING hnsw (embedding vector_l2_ops)",
        "ORDER BY embedding <-> '[0.5,0.5,0.5]' LIMIT 5",
        "USING bm25 (content) WITH (text_config = 'english')",
        "ORDER BY content <@> 'database system' LIMIT 1",
    ):
        assert statement in text
    assert "items_embedding_idx" in text
    assert "scale_embedding_idx" in text
