# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Push-gate policy constants shared between the gate and brief checks."""

REFUSE = False
REQUIRED_STAGES = ("affected-tests", "gazelle", "prose", "lint-baselines")
