# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""An integration fixture outside the scanned unit tests."""

import subprocess


def live() -> None:
    subprocess.run(["tool"], check=True)
