"""Loaders for tbhbdev configuration and XDG base directories."""

import os
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class BaseDirs:
    """Resolved home and XDG base directories."""

    home: Path
    config_home: Path
    state_home: Path
    data_home: Path
    cache_home: Path


def _xdg_dir(env: Mapping[str, str], var: str, default: Path) -> Path:
    value = env.get(var)
    if value is not None and Path(value).is_absolute():
        return Path(value)
    return default


def load_base_dirs(
    env: Mapping[str, str] | None = None,
    home: Path | None = None,
) -> BaseDirs:
    """Resolve XDG base directories from ENV and HOME.

    Unset, empty, or relative XDG_*_HOME overrides fall back to the XDG default
    under HOME.
    """
    resolved_env = os.environ if env is None else env
    resolved_home = Path.home() if home is None else home
    return BaseDirs(
        home=resolved_home,
        config_home=_xdg_dir(
            resolved_env, "XDG_CONFIG_HOME", resolved_home / ".config"
        ),
        state_home=_xdg_dir(
            resolved_env, "XDG_STATE_HOME", resolved_home / ".local" / "state"
        ),
        data_home=_xdg_dir(
            resolved_env, "XDG_DATA_HOME", resolved_home / ".local" / "share"
        ),
        cache_home=_xdg_dir(resolved_env, "XDG_CACHE_HOME", resolved_home / ".cache"),
    )
