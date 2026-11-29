# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A unit test fixture that uses every banned thing."""

import subprocess
import time


def planted() -> None:
    subprocess.run(["tool"], check=True)
    socket.create_connection(("localhost", 80))
    Path("data.txt").write_text("data")
    command = ["git", "status"]
    time.sleep(1)
