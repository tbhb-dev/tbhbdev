# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Shared tenacity retry configurations."""

from typing import TYPE_CHECKING

from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
    wait_fixed,
)

if TYPE_CHECKING:
    from tenacity.wait import wait_base

type ExceptionTypes = type[Exception] | tuple[type[Exception], ...]


def _retrying(
    retry_on: ExceptionTypes,
    *,
    attempts: int,
    wait: wait_base,
) -> Retrying:
    if attempts < 1:
        msg = "attempts must be at least 1"
        raise ValueError(msg)
    return Retrying(
        retry=retry_if_exception_type(retry_on),
        stop=stop_after_attempt(attempts),
        wait=wait,
        reraise=True,
    )


def backoff(
    retry_on: ExceptionTypes,
    *,
    attempts: int = 3,
    initial: float = 0.5,
    maximum: float = 30.0,
    jitter: float = 1.0,
) -> Retrying:
    """Retry RETRY_ON with bounded exponential backoff and jitter."""
    return _retrying(
        retry_on,
        attempts=attempts,
        wait=wait_exponential_jitter(
            multiplier=initial,
            max=maximum,
            jitter=jitter,
        ),
    )


def fixed(
    retry_on: ExceptionTypes,
    *,
    attempts: int = 3,
    wait: float = 1.0,
) -> Retrying:
    """Retry RETRY_ON with a fixed delay between attempts."""
    return _retrying(
        retry_on,
        attempts=attempts,
        wait=wait_fixed(wait),
    )
