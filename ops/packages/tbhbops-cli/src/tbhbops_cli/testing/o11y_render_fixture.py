# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""Shared render helpers and environment fixtures for `o11y render` tests."""

import io
from dataclasses import replace
from pathlib import Path

from tbhbops_cli import cli
from tbhbops_cli.o11y import filesystem
from tbhbops_cli.testing.o11y_fixture import SOURCE, Fake

OUTPUT = Path("/output")
RENDER_ENV = {
    "O11Y_DATA_DIR": "/srv/data",
    "O11Y_GRAFANA_ROOT_URL": "https://grafana.example.invalid/",
    "O11Y_GRAFANA_OWNER_LOGIN": "owner@example.invalid",
}
RENDER_MAIL = {
    "O11Y_ALERT_EMAIL_TO": "recipient@example.invalid",
    "O11Y_ALERT_SMTP_HOST": "relay.example.invalid",
    "O11Y_ALERT_SMTP_PORT": "587",
    "O11Y_ALERT_SMTP_USER": "mailer@example.invalid",
    "O11Y_ALERT_SMTP_FROM": "sender@example.invalid",
}


def render_run(
    fs: filesystem.Filesystem,
    env: dict[str, str] | None = None,
    *args: str,
    source: Path = SOURCE,
    output: Path = OUTPUT,
) -> tuple[int, str, str]:
    """Run `o11y render` against `fs` and return `(code, stdout, stderr)`."""
    out, err = io.StringIO(), io.StringIO()
    system = replace(
        cli.real_system(), filesystem=fs, env=RENDER_ENV if env is None else env
    )
    code = cli.run(
        ["o11y", "render", "--source", str(source), "--out", str(output), *args],
        system,
        out,
        err,
    )
    return code, out.getvalue(), err.getvalue()


def targets(fs: Fake) -> dict[str, str]:
    """Read `O11Y_CONFIG_*` entries from the rendered release `.env`."""
    return dict(
        line.split("=", 1)
        for line in fs.files[OUTPUT / "release/.env"].splitlines()
        if line.startswith("O11Y_CONFIG_")
    )
