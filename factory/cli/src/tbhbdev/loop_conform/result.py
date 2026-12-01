# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The outcome of one conformance check, shared by the command and the checks."""

from dataclasses import dataclass
from typing import Literal

Status = Literal["PASS", "FAIL", "SKIP"]


@dataclass(frozen=True)
class Result:
    status: Status
    reason: str
