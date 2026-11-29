# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""A pure module fixture that imports an I/O module."""

import shutil


def planted() -> str | None:
    return shutil.which("tool")
