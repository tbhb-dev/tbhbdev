# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Shared run-host preparation and Bazel output-base helpers."""

import dataclasses
import getpass
import hashlib
import os
from typing import TYPE_CHECKING

from tbhbdev.agent import credentials, runfiles
from tbhbdev.agent.bundle import home
from tbhbdev.agent.model import RunPaths
from tbhbdev.agent.run_host import bazel_cache as host_bazel_cache
from tbhbdev.agent.run_host import state
from tbhbdev.testing.builders.agent_host_example import make_run

if TYPE_CHECKING:
    from pathlib import Path

    from pytest_mock import MockerFixture


def shipped_bundle(tmp_path: Path, mocker: MockerFixture) -> Path:
    bundle = tmp_path / "state with spaces/agent-runs/n.cli"
    target = str(bundle / "lib/tbhbdev/__init__.py")
    mocker.patch.object(home, "module_file", autospec=True, return_value=target)
    return bundle


def preparation(run: state.Run) -> state.Prepared:
    paths = RunPaths(
        str(run.home),
        str(runfiles.private_dir(run.home / "worktree")),
        str(run.tmpdir),
        str(runfiles.private_dir(run.tmpdir.parent / "codex")),
        str(run.tmpdir / "audit"),
    )
    return state.Prepared(
        paths,
        credentials.Delivery({}, None, claude_profile=None),
        None,
    )


def bazel_run(tmp_path: Path) -> tuple[state.Run, state.Prepared]:
    run = make_run(tmp_path)
    prepared = preparation(run)
    bases = host_bazel_cache.bazel_bases(run.home, prepared.paths.worktree)
    return run, dataclasses.replace(prepared, bases=bases)


def make_base(prepared: state.Prepared) -> Path:
    base = prepared.bases[0]
    base.mkdir(parents=True)
    return base


def bazel_base(run: state.Run, worktree: Path) -> Path:
    name = hashlib.md5(
        os.path.realpath(worktree).encode(), usedforsecurity=False
    ).hexdigest()
    return run.home / ".cache/bazel" / f"_bazel_{getpass.getuser()}" / name
