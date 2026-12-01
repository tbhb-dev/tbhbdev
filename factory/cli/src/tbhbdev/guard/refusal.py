# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns
"""The refusal message type that guard checks return."""

from typing import Self


class Refusal(str):
    """A refusal message that carries the name of the rule that refused."""

    __slots__ = ("rule",)

    rule: str

    def __new__(cls, rule: str, message: str) -> Self:
        """The message text, tagged with ``rule``."""
        refusal = super().__new__(cls, message)
        refusal.rule = rule
        return refusal
