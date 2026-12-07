"""Read the settings used by agent commands."""

from tbhbdev import userconfig
from tbhbdev.config import agent
from tbhbdev.config.loader import known_host_names
from tbhbdev.config.loader import load_agent as load
from tbhbdev.config.model import DEFAULT_BAZEL_BASE_MIN_AGE_DAYS
from tbhbdev.support.model import Invalid

__all__ = ["bazel_base_min_age_days", "known_host_names", "load"]


def bazel_base_min_age_days() -> int:
    """Read optional `[agent] bazel_base_min_age_days`, defaulting to 2 days."""
    try:
        table = userconfig.optional_table("agent")
    except (userconfig.ConfigError, OSError, UnicodeError) as exc:
        message = f"{userconfig.path()}: config cannot be read: {exc}"
        raise userconfig.ConfigError(message) from exc
    if table is None:
        return DEFAULT_BAZEL_BASE_MIN_AGE_DAYS
    try:
        return agent.bazel_base_min_age_days(table)
    except Invalid as exc:
        message = f"{userconfig.path()}: {exc}"
        raise userconfig.ConfigError(message) from exc
