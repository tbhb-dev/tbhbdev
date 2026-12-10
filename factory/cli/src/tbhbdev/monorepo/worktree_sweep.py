"""Run the daily worktree classifier and apply its plan."""

import os
import subprocess  # nosec B404
import sys
from datetime import UTC, datetime
from pathlib import Path
from time import time
from typing import TYPE_CHECKING

from tbhbdev.support.base_dirs import load_base_dirs
from tbhbdev.support.timestamps import utc_compact

if TYPE_CHECKING:
    from collections.abc import Mapping


def run(log: Path, env: Mapping[str, str], *argv: Path) -> None:
    with log.open("wb") as stream:
        try:
            subprocess.run(  # nosec B603
                argv, env=env, stdout=stream, stderr=subprocess.STDOUT, check=False
            )
        except OSError as exc:
            stream.write(f"{argv[0]}: {exc.strerror}\n".encode())


def main(_argv: list[str], _prog: str) -> int:
    classify = os.environ.get("TBHB_WORKTREE_CLASSIFY", "")
    apply = os.environ.get("TBHB_WORKTREE_APPLY", "")
    if "" in (classify, apply):
        return 0
    dirs = load_base_dirs()
    home = dirs.home
    env = os.environ | {
        "PATH": f"/opt/homebrew/bin:/usr/local/bin:{home}/.local/bin:/usr/bin:/bin"
    }
    state = dirs.state_home
    stamp = utc_compact(datetime.fromtimestamp(time(), UTC))
    directory = state / "tbhb/2026-11-13-tools-worktree-sweep" / stamp
    directory.mkdir(parents=True, exist_ok=True)
    run(
        directory / "classify.log",
        env,
        Path(classify),
        directory,
    )
    apply_output = directory / "apply.out"
    run(
        apply_output,
        env,
        Path(apply),
        directory / "plan.tsv",
        directory / "apply.log",
    )
    sys.stdout.buffer.write(apply_output.read_bytes())
    return 0
