"""Paths to the active CLI bundle and its programs."""

from typing import TYPE_CHECKING

import tbhbdev
from tbhbdev import bundle_home

if TYPE_CHECKING:
    from pathlib import Path

_BIN_DIR = "bin"
_PROGRAM = "tbhbdev"


def module_file() -> str | None:
    return tbhbdev.__file__


def root() -> Path | None:
    return bundle_home.root_for(module_file())


def program() -> str:
    directory = bin_dir()
    return _PROGRAM if directory is None else str(directory / _PROGRAM)


def bin_dir() -> Path | None:
    bundle = root()
    return None if bundle is None else bundle / _BIN_DIR
