# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import os
import subprocess
from pathlib import Path

import pytest

CONTAINER = Path(__file__).parents[1]
REPOSITORY = "ghcr.io/tbhb-dev/tbhbdev-web"


def digest(letter: str) -> str:
    return letter * 64


@pytest.fixture
def dist(tmp_path: Path) -> Path:
    path = tmp_path / "dist"
    path.mkdir()
    (path / "version.json").write_text("{}")
    return path


def publish(dist: Path, site: Path, letter: str, command: str = "true") -> None:
    subprocess.run(
        ["sh", str(CONTAINER / "publish.sh"), str(dist), str(site), command],
        check=True,
        env={**os.environ, "IMAGE": f"{REPOSITORY}@sha256:{digest(letter)}"},
    )


def current(site: Path) -> str:
    return os.readlink(site / "current")


def folders(site: Path) -> set[str]:
    return {path.name for path in site.iterdir() if path.name != "current"}


def test_two_digests_publish_and_roll_back_to_the_first(
    dist: Path, tmp_path: Path
) -> None:
    site = tmp_path / "factory"
    publish(dist, site, "a")
    assert current(site) == digest("a")
    assert (site / "current" / "version.json").read_text() == "{}"
    publish(dist, site, "b")
    assert current(site) == digest("b")
    publish(dist, site, "a")
    assert current(site) == digest("a")
    assert folders(site) == {digest("a"), digest("b")}


def test_the_newest_three_folders_stay(dist: Path, tmp_path: Path) -> None:
    site = tmp_path / "factory"
    for index, letter in enumerate("abcd"):
        publish(dist, site, letter)
        os.utime(site / digest(letter), (index, index))
    assert folders(site) == {digest(letter) for letter in "bcd"}
    assert current(site) == digest("d")


def test_the_check_needs_current_to_name_its_digest(dist: Path, tmp_path: Path) -> None:
    site = tmp_path / "factory"
    publish(dist, site, "a")
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    wget = bin_dir / "wget"
    wget.write_text("#!/bin/sh\nexit 0\n")
    wget.chmod(0o755)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}"}

    def check(letter: str) -> int:
        image = f"{REPOSITORY}@sha256:{digest(letter)}"
        return subprocess.run(
            ["sh", str(CONTAINER / "check.sh"), str(site)],
            check=False,
            env={**env, "IMAGE": image},
        ).returncode

    assert check("a") == 0
    assert check("b") != 0
