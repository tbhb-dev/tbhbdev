# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

import subprocess
import time


def advance(items, handle):
    for item in items:
        subprocess.run(["gh", "pr", "view", item], check=True)
        time.sleep(1)
    lines = handle.readlines()
    return sum(list(lines))
