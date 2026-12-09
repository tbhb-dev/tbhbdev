"""A temporary HOME, a bin of fakes and a repository for installer tests."""

import subprocess  # nosec B404
from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from tbhbdev.testing.files import read_jsonl

if TYPE_CHECKING:
    from pathlib import Path


ORIGIN = "git@github.com:tbhb-dev/example.git"


@dataclass
class World:
    """A temp HOME, a bin of fakes on PATH, and a tbhb-dev repository."""

    home: Path
    bin: Path
    repo: Path

    def prek_calls(self) -> list[list[str]]:
        # The fake prek logs each call as a JSON array of its arguments.
        return cast("list[list[str]]", read_jsonl(self.bin / "prek.log"))

    def prek_cwds(self) -> set[str]:
        return set((self.bin / "prek.cwd").read_text().splitlines())

    def stages(self, *names: str) -> None:
        (self.bin / "prek.stages").write_text(" ".join(names))

    @property
    def hooks(self) -> Path:
        return self.repo / ".git" / "hooks"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(  # nosec B603 B607
        ["git", *args], cwd=cwd, capture_output=True, text=True, check=True
    ).stdout.strip()


def make_repo(path: Path, origin: str | None = ORIGIN) -> Path:
    path.mkdir(parents=True)
    git(path, "init", "-q")
    if origin:
        git(path, "remote", "add", "origin", origin)
    return path.resolve()
