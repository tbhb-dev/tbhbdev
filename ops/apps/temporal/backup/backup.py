#!/usr/bin/env python3
"""Dump the Temporal databases and roles, encrypt them and write checksums."""

import argparse
import hashlib
import subprocess  # nosec B404 - fixed argv commands, no shell
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

DOCKER = "/usr/local/bin/docker"
# The image in compose.yaml: pg_dump must match the server's major version.
IMAGE = "postgres:16@sha256:ce81150802644ddfac1db4da9e63be6f2a3818aa6ee98a7a28838aeea65dc37a"
NETWORK = "temporal_default"
HOST = "postgres"
APP_ROLE = "temporal"
SUPERUSER = "postgres"
DATABASES = ("temporal", "temporal_visibility")


def dump(
    docker: str, password_file: Path, user: str, command: list[str], output: Path
) -> None:
    """Run a Postgres client in a container, writing its output to a file.

    The password is read from the mounted secret file inside the container, so
    it appears in no argument, environment listing or log.
    """
    argv = [
        docker,
        "run",
        "--rm",
        # The plaintext dump goes to stdout: keep it out of Docker's logs.
        "--log-driver",
        "none",
        "--memory",
        "256m",
        "--network",
        NETWORK,
        "-v",
        f"{password_file}:/run/secrets/pw:ro",
        IMAGE,
        "sh",
        "-c",
        'PGPASSWORD=$(cat /run/secrets/pw) exec "$@"',
        "sh",
        *command,
        "-h",
        HOST,
        "-U",
        user,
    ]
    with output.open("wb") as handle:
        result = subprocess.run(  # nosec B603
            argv, stdout=handle, stderr=subprocess.PIPE, check=False
        )
    if result.returncode:
        message = (
            f"{command[0]} failed: {result.stderr.decode(errors='replace').strip()}"
        )
        raise RuntimeError(message)


def encrypt(plaintext: Path, encrypted: Path, passphrase_file: Path) -> None:
    subprocess.run(  # nosec B603
        [
            "openssl",
            "enc",
            "-aes-256-cbc",
            "-pbkdf2",
            "-salt",
            "-in",
            str(plaintext),
            "-out",
            str(encrypted),
            "-pass",
            f"file:{passphrase_file}",
        ],
        check=True,
        capture_output=True,
    )


def backup(
    destination: Path,
    passphrase_file: Path,
    app_password_file: Path,
    superuser_password_file: Path,
    docker: str,
) -> list[Path]:
    if not destination.is_dir():
        message = "destination must be an existing directory"
        raise ValueError(message)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    jobs = [
        (
            f"{database}.dump-{stamp}.enc",
            app_password_file,
            APP_ROLE,
            ["pg_dump", "-Fc", "-d", database],
        )
        for database in DATABASES
    ]
    jobs.append(
        (
            f"roles.sql-{stamp}.enc",
            superuser_password_file,
            SUPERUSER,
            ["pg_dumpall", "--roles-only"],
        )
    )
    published = []
    # Nothing reaches the destination until every dump has succeeded.
    with tempfile.TemporaryDirectory(prefix="temporal-backup-") as scratch:
        staged = []
        for name, password_file, user, command in jobs:
            plaintext = Path(scratch) / "plain"
            encrypted = Path(scratch) / name
            dump(docker, password_file, user, command, plaintext)
            encrypt(plaintext, encrypted, passphrase_file)
            plaintext.unlink()
            staged.append(encrypted)
        for encrypted in staged:
            target = destination / encrypted.name
            pending = target.with_suffix(".partial")
            pending.write_bytes(encrypted.read_bytes())
            pending.replace(target)
            digest = hashlib.sha256(target.read_bytes()).hexdigest()
            target.with_suffix(target.suffix + ".sha256").write_text(
                f"{digest}  {target.name}\n", encoding="ascii"
            )
            published.append(target)
    return published


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--destination", type=Path, required=True)
    parser.add_argument("--passphrase-file", type=Path, required=True)
    parser.add_argument("--app-password-file", type=Path, required=True)
    parser.add_argument("--superuser-password-file", type=Path, required=True)
    parser.add_argument("--docker", default=DOCKER)
    args = parser.parse_args(argv)
    try:
        backup(
            args.destination,
            args.passphrase_file,
            args.app_password_file,
            args.superuser_password_file,
            args.docker,
        )
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as error:
        print(f"Temporal backup failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
