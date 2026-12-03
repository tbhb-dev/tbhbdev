"""Locate the active CLI bundle from the package location."""

from pathlib import Path

import tbhbdev

_BUNDLE_SUFFIX = ".cli"
_RUNS_DIR = "agent-runs"
_LIB_DIR = "lib"


def root_for(location: str | None) -> Path | None:
    """The active ``NAME.cli`` bundle directory for ``location``, or ``None``."""
    if location is None:
        return None
    path = Path(location)
    if not path.is_absolute():
        return None
    for folder in path.parents:
        bundle = folder.parent
        if (
            folder.name == _LIB_DIR
            and bundle.suffix == _BUNDLE_SUFFIX
            and bundle.parent.name == _RUNS_DIR
        ):
            return bundle
    return None


def root() -> Path | None:
    """The active ``NAME.cli`` bundle directory, or ``None`` outside a bundle."""
    return root_for(tbhbdev.__file__)
