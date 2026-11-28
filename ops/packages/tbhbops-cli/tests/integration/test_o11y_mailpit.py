# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify the Mailpit alert-mail compose entrypoint script under /bin/sh."""

import hashlib
import subprocess
from pathlib import Path

import pytest
import yaml
from tbhbops.o11y import init, smoke

ROOT = next(p for p in Path(__file__).parents if (p / "o11y/compose.yaml").exists())


@pytest.mark.parametrize("draw", [b"\x01", b"\x02"])
def test_mailpit_reads_the_run_smtp_secret(tmp_path: Path, draw: bytes) -> None:
    config = yaml.safe_load((ROOT / "o11y/compose.tools.yaml").read_text())
    service = config["services"]["alert-mail"]
    assert service["volumes"] == [
        "${O11Y_DATA_DIR:?}/secrets/alert_smtp_password:/run/o11y/alert_smtp_password:ro"
    ]
    assert service["entrypoint"] == ["/bin/sh", "-c"]
    assert service["profiles"] == ["tools"]
    password = dict(
        smoke.sentinels(
            (*(draw * s.length for s in init.SECRETS), draw * 16, draw * 16)
        ).values
    )[init.SMTP]
    secret = tmp_path / "secret"
    auth = tmp_path / "auth"
    secret.write_bytes(password)
    script = (
        service["command"][0]
        .replace("/run/o11y/alert_smtp_password", str(secret))
        .replace(str(Path("/") / "tmp" / "smtp-auth"), str(auth))
        .replace("exec /mailpit", "exec true")
    )
    result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, check=False)
    assert result.returncode == 0
    assert result.stdout == result.stderr == b""
    assert (
        hashlib.sha256(auth.read_bytes()).digest()
        == hashlib.sha256(b"smoke-user:" + password + b"\n").digest()
    )
    assert auth.stat().st_mode & 0o777 == 0o600
    assert "--smtp-auth-file" in script
    assert "--smtp-require-starttls" in script
    assert "--smtp-tls-cert sans:alert-mail --smtp-tls-key sans:alert-mail" in script
    secret.unlink()
    result = subprocess.run(["/bin/sh", "-c", script], capture_output=True, check=False)
    assert result.returncode != 0
