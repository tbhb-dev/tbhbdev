# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Verify cross-process file lock release for deployment transactions."""

import subprocess
import sys
lazy from pathlib import Path

import pytest

from tbhbops.deploy.transaction import BusyError, Lock


def test_flock_released_when_owner_exits(trusted_tree: Path) -> None:
    path = trusted_tree / "lock"
    script = (
        "import fcntl,sys,time; f=open(sys.argv[1], 'a'); "
        "fcntl.flock(f, fcntl.LOCK_EX); print('ready', flush=True); time.sleep(30)"
    )
    with subprocess.Popen(
        [sys.executable, "-c", script, str(path)], stdout=subprocess.PIPE
    ) as child:
        assert child.stdout is not None
        assert child.stdout.readline() == b"ready\n"
        lock = Lock(trusted_tree)
        with pytest.raises(BusyError, match=r"^live deploy lock$"):
            lock.acquire()
        child.kill()
        child.wait()
    lock.acquire()
    lock.release()
