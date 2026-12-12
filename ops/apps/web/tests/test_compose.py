# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import subprocess
from pathlib import Path

import yaml

COMPOSE = Path(__file__).parents[1] / "compose.yaml"


def test_publish_and_roll_back(tmp_path: Path) -> None:
    compose = yaml.safe_load(COMPOSE.read_text())
    web = compose["services"]["web"]
    publisher = compose["services"]["publish"]
    assert web["depends_on"]["publish"]["condition"] == "service_completed_successfully"
    assert web["entrypoint"] == ["/bin/busybox"]
    assert web["command"] == ["httpd", "-f", "-p3000", "-h/srv/dist"]
    assert web["healthcheck"]["test"][-1] == "http://127.0.0.1:3000/version.json"
    assert publisher["image"] == web["image"] == publisher["environment"]["IMAGE"]
    assert publisher["entrypoint"] == ["/bin/busybox", "sh"]
    assert publisher["volumes"] == ["caddy-sites:/sites"]
    assert compose["volumes"]["caddy-sites"]["external"] is True

    flags, script, name, source, site = publisher["command"]
    assert (source, site) == ("/srv/dist", "/sites/factory")
    dist = tmp_path / "dist"
    dist.mkdir()
    site_root = tmp_path / "sites" / "factory"
    current = site_root / "current"
    a, b, c, d = (f"sha256:{digit * 64}" for digit in "abcd")
    for digest, retained in [
        (a, {a}),
        (b, {a, b}),
        (a, {a, b}),
        (c, {a, b, c}),
        (d, {a, c, d}),
        (b, {b, c, d}),
    ]:
        (dist / "version.json").write_text(digest)
        result = subprocess.run(  # nosec B603: run the checked-in Compose publisher
            [
                "/bin/sh",
                flags,
                script.replace("$$", "$"),
                name,
                str(dist),
                str(site_root),
            ],
            env={**os.environ, "IMAGE": f"test/web@{digest}"},
            check=False,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == 0, result.stderr
        assert current.readlink() == Path(digest)
        assert (current / "version.json").read_text() == digest
        assert {path.name for path in site_root.iterdir()} == retained | {
            ".releases",
            "current",
        }
