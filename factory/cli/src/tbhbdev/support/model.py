"""Validation and model types shared by CLI packages."""

import re
from dataclasses import dataclass
from enum import StrEnum

# Measured 2026-12-11: peak resident memory per run ranges from 1.0 to 4.3 GiB
# across the launch hosts. 4096 MiB keeps a fifth reservation within 22 GiB
# available (5 * 4096 <= 22528 MiB).
DEFAULT_RUN_MEMORY_MIB = 4096
DEFAULT_MAX_CONCURRENT_RUNS = 3

# The launcher sets this for hooks that lack a native harness version.
LAUNCH_VERSION_ENV = "TBHB_HARNESS_VERSION"

# Exec marks every managed run; the run's git hooks also name it.
MANAGED_RUN_ENV = ("TBHBDEV_AGENT_RUN", "TBHBDEV_RUN_NAME")

# An identifier that reaches a file name, a tmux session name or an argv: run
# names, accounts, profiles and the run's class, variant and role.
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")


class Invalid(ValueError):  # noqa: N818 -- the message names the invalid value
    """A setting, repo argument or run request that fails validation."""


class Harness(StrEnum):
    CODEX = "codex"
    CLAUDE = "claude"
    AGY = "agy"


class Profile(StrEnum):
    """The purpose of a run."""

    BUILD = "build"
    REVIEW = "review"
    READ = "read"
    SCRATCH = "scratch"


class OS(StrEnum):
    LINUX = "linux"
    MACOS = "macos"


@dataclass(frozen=True)
class Afakt:
    """Where a host's runs go in afakt.

    `llm_profiles` pairs `codex` and Claude sources with afakt's LLM profiles.
    """

    socket: str
    worker: str
    image: str
    llm_profiles: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Host:
    name: str
    os: OS
    shell: str
    account: str
    accounts: tuple[str, ...]
    tbhbdev: str | None = None
    load_limit: int | None = None
    min_memory_available_percent: int = 20
    max_swap_used_percent: int = 80
    max_memory_pressure_avg10: int = 10
    max_memory_pressure_level: int = 4
    limits_warn_only: bool = False
    max_concurrent_runs: int = DEFAULT_MAX_CONCURRENT_RUNS
    build_shims: bool = True
    auto_select: bool = False
    afakt: Afakt | None = None
