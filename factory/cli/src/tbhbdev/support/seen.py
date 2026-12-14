# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Filter items whose keys have already been seen."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Callable, Hashable, Iterable, Iterator


def unseen[T, K: Hashable](
    items: Iterable[T], previous: Iterable[K], *, key: Callable[[T], K]
) -> Iterator[T]:
    """Yield the first item for each new key without changing the prior keys."""
    known = set(previous)
    for item in items:
        item_key = key(item)
        if item_key not in known:
            known.add(item_key)
            yield item
