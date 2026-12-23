"""Validated values from the CLI configuration."""

from dataclasses import dataclass
from enum import StrEnum

from tbhbdev.support.model import DEFAULT_RUN_MEMORY_MIB, Harness, Host, Profile

DEFAULT_BAZEL_BASE_MIN_AGE_DAYS = 2
DEFAULT_CODEX_SUBAGENT_MODEL = "gpt-6.1-sol"
DEFAULT_CLAUDE_ACCOUNTS = ("primary", "admin")
# 2026-12-24T02:01:00Z: when the secondary Claude account joins rotation.
DEFAULT_CLAUDE_DELAYED_ACCOUNT = ("secondary", 1798077660)


@dataclass(frozen=True)
class ProfileModel:
    """One provider's harness and model ID in a launch profile."""

    provider: str
    harness: Harness
    model: str


@dataclass(frozen=True)
class LaunchProfile:
    """Default model pool, effort, and Claude account rule for a launch profile."""

    name: str
    exec_profile: Profile
    models: tuple[ProfileModel, ...]
    effort: str = "high"
    claude_accounts: tuple[str, ...] = DEFAULT_CLAUDE_ACCOUNTS
    claude_delayed_account: tuple[str, int] | None = DEFAULT_CLAUDE_DELAYED_ACCOUNT


_SMALL_MODELS = (
    ProfileModel("claude", Harness.CLAUDE, "claude-haiku-5-5"),
    ProfileModel("openai", Harness.CODEX, "gpt-6-luna"),
    ProfileModel("gemini", Harness.AGY, "gemini-4-hydrogen-high"),
)
_MIDDLE_MODELS = (
    ProfileModel("claude", Harness.CLAUDE, "claude-sonnet-5-6"),
    ProfileModel("openai", Harness.CODEX, "gpt-6.2-sol"),
    ProfileModel("gemini", Harness.AGY, "gemini-helium-high"),
)
_LARGE_MODELS = (
    ProfileModel("claude", Harness.CLAUDE, "claude-opus-5-6"),
    ProfileModel("openai", Harness.CODEX, "gpt-6.3-astra"),
    ProfileModel("gemini", Harness.AGY, "gemini-4-neon-high"),
)

DEFAULT_LAUNCH_PROFILES: tuple[LaunchProfile, ...] = (
    LaunchProfile("build", Profile.BUILD, _MIDDLE_MODELS),
    LaunchProfile("build-review", Profile.REVIEW, _MIDDLE_MODELS),
    LaunchProfile("design", Profile.BUILD, _LARGE_MODELS),
    LaunchProfile("design-review", Profile.REVIEW, _LARGE_MODELS),
    LaunchProfile("plan", Profile.BUILD, _LARGE_MODELS),
    LaunchProfile("plan-review", Profile.REVIEW, _LARGE_MODELS),
    LaunchProfile("triage", Profile.BUILD, _SMALL_MODELS),
    LaunchProfile("merge", Profile.BUILD, _SMALL_MODELS),
    LaunchProfile(
        "security",
        Profile.BUILD,
        (_LARGE_MODELS[0],),
        claude_accounts=("primary",),
        claude_delayed_account=None,
    ),
    LaunchProfile(
        "security-review",
        Profile.REVIEW,
        (_LARGE_MODELS[0],),
        claude_accounts=("primary",),
        claude_delayed_account=None,
    ),
    LaunchProfile(
        "security-build",
        Profile.BUILD,
        (_MIDDLE_MODELS[0],),
        claude_accounts=("primary",),
        claude_delayed_account=None,
    ),
)
LAUNCH_PROFILE_NAMES: tuple[str, ...] = tuple(p.name for p in DEFAULT_LAUNCH_PROFILES)


class WebSearch(StrEnum):
    LIVE = "live"
    CACHED = "cached"
    DISABLED = "disabled"


@dataclass(frozen=True)
class SandboxPath:
    """The `PATH` entries a run gets on each OS."""

    linux: tuple[str, ...]
    macos: tuple[str, ...]


@dataclass(frozen=True)
class Sandbox:
    audit_dir: str
    path: SandboxPath
    host_path: tuple[str, ...] = ()
    network_domains: tuple[str, ...] = ()


@dataclass(frozen=True)
class Codex:
    """Codex's `web_search` setting for each run profile.

    `subagent_model` is the model Codex gives a spawned agent whose spawn names
    none. A spawn that names a model keeps it, so this is a default, not a pin.
    """

    web_search_build: WebSearch
    web_search_review: WebSearch
    subagent_model: str = DEFAULT_CODEX_SUBAGENT_MODEL


@dataclass(frozen=True)
class Credentials:
    """One account's secret references and signing key source."""

    account: str
    gh: str | None
    docker: str | None
    reviews_app_client_id: str | None
    reviews_app_pem: str | None
    signing: str
    pull_requests_app_client_id: str | None = None
    pull_requests_app_pem: str | None = None
    issues_app_client_id: str | None = None
    issues_app_pem: str | None = None
    requests_app_client_id: str | None = None
    requests_app_pem: str | None = None


@dataclass(frozen=True)
class ClaudeProfile:
    """A Claude auth profile: `name` as config spells it, and its token reference."""

    name: str
    token: str


@dataclass(frozen=True)
class Claude:
    """The profiles, and the name of the one a run uses by default."""

    default_profile: str
    profiles: tuple[ClaudeProfile, ...]


@dataclass(frozen=True)
class Settings:
    """The validated `[agent]` table. Durations are in seconds unless named."""

    launch_wait_seconds: int
    agy_timeout_seconds: int
    kill_grace_seconds: int
    max_run_minutes: int | None
    sockets_dir: str
    sandbox: Sandbox
    codex: Codex
    credentials: tuple[Credentials, ...]
    claude: Claude
    hosts: tuple[Host, ...]
    agy_build_timeout_seconds: int = 3600
    otel_endpoint: str | None = None
    run_memory_mib: int = DEFAULT_RUN_MEMORY_MIB
    review_memory_mib: int = DEFAULT_RUN_MEMORY_MIB
    worker_path: str | None = None
    bazel_base_min_age_days: int = DEFAULT_BAZEL_BASE_MIN_AGE_DAYS
    launch_profiles: tuple[LaunchProfile, ...] = DEFAULT_LAUNCH_PROFILES
