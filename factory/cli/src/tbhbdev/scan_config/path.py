"""Where a run finds the private scan config.

A launch ships the config as ``NAME.scan.toml`` beside its ``NAME.cli``
bundle, and a run under that bundle reads it and never the home file. Outside
a launch the host's file in the home directory is read, as before.
"""

from pathlib import Path

from tbhbdev import bundle_home

HOME_FILE = ".config/gitleaks/private.toml"
_SHIPPED_SUFFIX = ".scan.toml"


def resolve() -> Path:
    """The scan config for this process.

    Raises:
        SystemExit: A launch's bundle has no ``NAME.scan.toml`` beside it.
    """
    bundle = bundle_home.root()
    if bundle is None:
        return Path.home() / HOME_FILE
    shipped = bundle.with_suffix(_SHIPPED_SUFFIX)
    if not shipped.is_file():
        message = (
            "cannot scan for secrets: the launch didn't include a scan config "
            f"({shipped})"
        )
        raise SystemExit(message)
    return shipped
