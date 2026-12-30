"""The data types of `tbhbdev agent`: settings, hosts and the run request.

These are plain frozen values. The modules under `decisions/` build and
validate them from values passed in, and no type here reads a file or runs a
process.
"""

from dataclasses import dataclass
from enum import StrEnum

from tbhbdev.config import model as config_model
from tbhbdev.support import model

# Keep the agent model's imports available to existing callers.
DEFAULT_RUN_MEMORY_MIB = model.DEFAULT_RUN_MEMORY_MIB
DEFAULT_MAX_CONCURRENT_RUNS = model.DEFAULT_MAX_CONCURRENT_RUNS
NAME = model.NAME
Harness = model.Harness
Host = model.Host
Invalid = model.Invalid
OS = model.OS
Profile = model.Profile

DEFAULT_BAZEL_BASE_MIN_AGE_DAYS = config_model.DEFAULT_BAZEL_BASE_MIN_AGE_DAYS
DEFAULT_CODEX_SUBAGENT_MODEL = config_model.DEFAULT_CODEX_SUBAGENT_MODEL
WebSearch = config_model.WebSearch
SandboxPath = config_model.SandboxPath
Sandbox = config_model.Sandbox
Codex = config_model.Codex
Credentials = config_model.Credentials
ClaudeProfile = config_model.ClaudeProfile
Claude = config_model.Claude
Settings = config_model.Settings

# The run request's schema version. A reader refuses any other version.
REQUEST_VERSION = 2
# The role of a run that ends in a report folder: no commit, push or pull request.
SPIKE_ROLE = "spike"


class RunKind(StrEnum):
    EXEC = "exec"


@dataclass(frozen=True)
class RunPaths:
    """The paths of one run, as absolute strings the caller has resolved.

    `audit_dir` is the run's resolved audit directory, which a review run may
    write. The private `tmpdir` holds tool handoffs. Its sibling `codex_home` holds
    the run's Codex configuration.
    """

    home: str
    worktree: str
    tmpdir: str
    codex_home: str
    audit_dir: str
    signing_socket: str | None = None
    run_log: str | None = None
    plans_dir: str | None = None


@dataclass(frozen=True)
class CodexPolicy:
    """Codex configuration for a full-access run."""

    approval_policy: str
    web_search: WebSearch
    subagent_model: str = DEFAULT_CODEX_SUBAGENT_MODEL


@dataclass(frozen=True)
class ClaudePolicy:
    """Claude's settings, the JSON object that `--settings` takes."""

    settings: dict[str, object]


@dataclass(frozen=True)
class AgyPolicy:
    """agy's policy, which carries no settings of its own."""


@dataclass(frozen=True)
class Policy:
    """The environment and settings a harness starts with."""

    harness: Harness
    profile: Profile
    env: dict[str, str]
    detail: CodexPolicy | ClaudePolicy | AgyPolicy
    tool_path: str


@dataclass(frozen=True)
class RunRequest:
    """The versioned run request the driver sends and run-host reads.

    It holds every run field and no credential. `commit` is the resolved commit
    of a review run, and `startup_deadline_seconds` bounds the run's startup.
    `attributes` are the `--attr` pairs, which become resource attributes.
    `size_exempt` is the repository's PR_SIZE_EXEMPT, for the run's environment.
    The schema version is `REQUEST_VERSION`.
    """

    kind: RunKind
    repo: str
    commit: str | None
    harness: Harness
    model: str
    effort: str
    profile: Profile
    claude_profile: str | None
    reason: str | None
    account: str
    timeout: int | None
    class_: str | None
    variant: str | None
    role: str | None
    unsandboxed: bool
    authorized_by: str | None
    startup_deadline_seconds: int
    fetch_refs: tuple[str, ...] = ()
    start_ref: str | None = None
    max_concurrent_runs: int | None = None
    expect_commit: bool = False
    no_commit: bool = False
    no_tools: bool = False
    attributes: tuple[tuple[str, str], ...] = ()
    job_kind: str | None = None
    plan_model: str | None = None
    size_exempt: str | None = None
