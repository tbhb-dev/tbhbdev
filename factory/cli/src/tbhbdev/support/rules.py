# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Select the outcome of the first applicable rule."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Iterable


def first_match[T, R](
    value: T, rules: Iterable[tuple[Callable[[T], bool], R]]
) -> R | None:
    """Evaluate predicates in order and return the first match, or None."""
    for applies, result in rules:
        if applies(value):
            return result
    return None
