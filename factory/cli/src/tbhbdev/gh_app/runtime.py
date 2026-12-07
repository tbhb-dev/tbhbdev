"""Environment and operating system dependencies for GitHub App tokens."""

import os
import shutil
import subprocess  # nosec B404
import time
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol
lazy from collections.abc import Callable

from tbhbdev import secrets
from tbhbdev.support.base_dirs import load_base_dirs
lazy from tbhbdev.support.model import Invalid

if TYPE_CHECKING:
    import httpx2

RUN_ENV = "TBHBDEV_AGENT_RUN"  # Set by exec in every run's environment.
# ruff wants `check` written out; False is subprocess.run's default.
NO_CHECK = False


class GitHubAppError(Exception):
    """A mint failed. The message never holds a token, a key or a JWT."""


class Reader(Protocol):
    def read(self, ref: str, /) -> str: ...


class OpenSSL(Protocol):
    def __call__(
        self, argv: list[str], data: bytes | None = None, /
    ) -> subprocess.CompletedProcess[bytes]: ...


@dataclass(frozen=True)
class Env:
    state: Path
    now: Callable[[], int]
    store: Callable[[], Reader]
    openssl: OpenSSL
    transport: httpx2.BaseTransport | None = None


def state_root(environ: dict[str, str], home: Path) -> Path:
    return load_base_dirs(env=environ, home=home).state_home / "gh-app"


def _resolve_openssl(resolve: Callable[[str], str] | None) -> str:
    executable = resolve("openssl") if resolve is not None else shutil.which("openssl")
    if executable is None:
        raise FileNotFoundError
    return executable


def run_openssl(
    argv: list[str],
    data: bytes | None = None,
    *,
    resolve: Callable[[str], str] | None = None,
) -> subprocess.CompletedProcess[bytes]:
    try:
        return subprocess.run(  # nosec B603 B607
            [_resolve_openssl(resolve), *argv],
            input=data,
            capture_output=True,
            check=NO_CHECK,
        )
    except FileNotFoundError, Invalid:
        message = "openssl isn't installed"
        raise GitHubAppError(message) from None


def clock() -> int:
    return int(time.time())


def default_env(*, resolve: Callable[[str], str] | None = None) -> Env:
    store = secrets.Store if resolve is None else lambda: secrets.Store(resolve=resolve)
    openssl: OpenSSL = (
        run_openssl
        if resolve is None
        else lambda argv, data=None: run_openssl(argv, data, resolve=resolve)
    )
    return Env(
        state_root(dict(os.environ), Path.home()),
        clock,
        store,
        openssl,
    )


def fill(handle: int, text: str) -> None:
    with os.fdopen(handle, "wb") as stream:
        stream.write(text.encode())
        stream.flush()
        os.fsync(stream.fileno())
