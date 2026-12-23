"""Parsing the user config's `[agent]` table into `Settings`.

The table arrives already parsed, as `userconfig.table` returns it. Parsing has
defaults for connection bounds, Codex's `web_search` and the host executable.
Errors name the key, as `[agent.sandbox] audit_dir must be ...`. The caller
adds the config file's path.
"""

import re
from pathlib import PurePosixPath
from typing import cast

from tbhbdev.config.model import (
    DEFAULT_BAZEL_BASE_MIN_AGE_DAYS,
    DEFAULT_CODEX_SUBAGENT_MODEL,
    DEFAULT_LAUNCH_PROFILES,
    Claude,
    ClaudeProfile,
    Codex,
    Credentials,
    LaunchProfile,
    ProfileModel,
    Sandbox,
    SandboxPath,
    Settings,
    WebSearch,
)
from tbhbdev.config.table import Table, parse_duration
from tbhbdev.support.model import (
    DEFAULT_MAX_CONCURRENT_RUNS,
    DEFAULT_RUN_MEMORY_MIB,
    NAME,
    OS,
    Host,
    Invalid,
)

__all__ = [
    "bazel_base_min_age_days",
    "find_launch_profile",
    "find_profile",
    "hosts",
    "parse",
    "parse_duration",
]

# DNS labels joined by dots, with the length limit used by agent hosts.
_HOST_LABEL = r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?"
_HOST_NAME = re.compile(rf"(?=.{{1,63}}\Z){_HOST_LABEL}(?:\.{_HOST_LABEL})*")

_PROGRAMS = ("bash", "zsh")
_MAX_PERCENT = 100


def find_profile(
    profiles: tuple[ClaudeProfile, ...], name: str
) -> ClaudeProfile | None:
    """The profile NAME selects, matching without regard to case."""
    return next((p for p in profiles if p.name.lower() == name.lower()), None)


def find_launch_profile(
    profiles: tuple[LaunchProfile, ...], name: str
) -> LaunchProfile | None:
    """The launch profile matching NAME, or None when absent."""
    return next((p for p in profiles if p.name == name), None)


def _launch_profiles(table: Table | None) -> tuple[LaunchProfile, ...]:
    if table is None:
        return DEFAULT_LAUNCH_PROFILES
    by_name = {p.name: p for p in DEFAULT_LAUNCH_PROFILES}
    for name in table.values:
        if name not in by_name:
            table.fail(name, "is not a recognized launch profile")
        base = by_name[name]
        entry = table.table(name)
        allowed = {m.provider for m in base.models}
        entry.only(*allowed, "effort", "claude_accounts")
        models = tuple(
            ProfileModel(m.provider, m.harness, entry.text(m.provider))
            if m.provider in entry.values
            else m
            for m in base.models
        )
        effort = entry.text("effort") if "effort" in entry.values else base.effort
        if "claude_accounts" in entry.values:
            accounts = entry.strings("claude_accounts")
            delayed = None
        else:
            accounts = base.claude_accounts
            delayed = base.claude_delayed_account
        by_name[name] = LaunchProfile(
            name=base.name,
            exec_profile=base.exec_profile,
            models=models,
            effort=effort,
            claude_accounts=accounts,
            claude_delayed_account=delayed,
        )
    return tuple(by_name[p.name] for p in DEFAULT_LAUNCH_PROFILES)


def _write_roots(table: Table, key: str = "write_roots") -> tuple[str, ...]:
    entries = table.paths(key)
    if any(
        e.startswith("~") or PurePosixPath(e).parent == PurePosixPath(e)
        for e in entries
    ):
        table.fail(
            key,
            "must be paths without a leading '~', an empty path or a root",
        )
    return entries


def _host_path(table: Table) -> tuple[str, ...]:
    if "host_path" not in table.values:
        return ()
    entries = _write_roots(table, "host_path")
    if any(not PurePosixPath(e).is_absolute() for e in entries):
        table.fail("host_path", "must contain absolute paths only")
    return entries


def _network_domains(table: Table) -> tuple[str, ...]:
    if table.values.get("network_domains") == []:
        return ()
    if "network_domains" not in table.values:
        return ()
    entries = table.strings("network_domains")
    if any(not _HOST_NAME.fullmatch(e) for e in entries):
        table.fail("network_domains", "must contain exact host names without wildcards")
    return entries


_OTEL_SHAPE = (
    "must be an http or https URL with no credentials, path, query or fragment"
)
# Match the whole http or https URL so quotes, control characters and `@`
# can't reach the config file. Parser errors don't quote the value.
_OTEL_URL = re.compile(
    r"https?://(?P<host>[a-z0-9.-]+)(?::(?P<port>[1-9][0-9]{0,4}))?/?"
)
MAX_PORT = 65535


def _otel_endpoint(root: Table, network_domains: tuple[str, ...]) -> str | None:
    """The base URL a harness exports telemetry to, which carries no credential.

    The URL has no path, so a token can't ride in it, and its host must be one
    the runs may already reach.
    """
    if "otel" not in root.values:
        return None
    table = root.table("otel")
    table.only("endpoint")
    endpoint = table.text("endpoint")
    match = _OTEL_URL.fullmatch(endpoint)
    if match is None:
        table.fail("endpoint", _OTEL_SHAPE)
    if match["port"] and int(match["port"]) > MAX_PORT:
        table.fail("endpoint", _OTEL_SHAPE)
    if match["host"] not in network_domains:
        table.fail("endpoint", "host must be listed in [agent.sandbox] network_domains")
    return endpoint


def _worker_path(root: Table) -> str | None:
    """The registered worker executable, which has no default."""
    if "worker" not in root.values:
        return None
    table = root.table("worker")
    table.only("path")
    path = table.path("path")
    if not path.startswith("/"):
        table.fail("path", "must be an absolute path")
    return path


def _sandbox(table: Table) -> Sandbox:
    table.only(
        "audit_dir",
        "path",
        "host_path",
        "network_domains",
        # Accepted for compatibility with existing configs.
        "write_roots",
        "denied_home_paths",
        "agy",
        "codex_network_proxy_opt_out",
        "agy_unsandboxed_opt_out",
        "codex_unsandboxed_opt_out",
    )
    path = table.table("path")
    path.only("linux", "macos")
    return Sandbox(
        audit_dir=table.path("audit_dir"),
        path=SandboxPath(linux=path.paths("linux"), macos=path.paths("macos")),
        host_path=_host_path(table),
        network_domains=_network_domains(table),
    )


def _codex(table: Table | None) -> Codex:
    if table is None:
        return Codex(WebSearch.LIVE, WebSearch.LIVE)
    table.only("web_search", "subagent_model")
    model = (
        table.text("subagent_model")
        if "subagent_model" in table.values
        else DEFAULT_CODEX_SUBAGENT_MODEL
    )
    if "web_search" not in table.values:
        return Codex(WebSearch.LIVE, WebSearch.LIVE, model)
    search = table.table("web_search")
    search.only("build", "review")
    return Codex(
        web_search_build=_search(search, "build"),
        web_search_review=_search(search, "review"),
        subagent_model=model,
    )


def _search(table: Table, key: str) -> WebSearch:
    return table.choice(key, WebSearch) if key in table.values else WebSearch.LIVE


def _check_name(table: Table, key: str, text: str, pattern: re.Pattern[str]) -> str:
    if not pattern.fullmatch(text):
        table.fail(key, f"must match {pattern.pattern}")
    return text


def _app_pair(table: Table, prefix: str) -> tuple[str | None, str | None]:
    keys = (f"{prefix}_client_id", f"{prefix}_pem")
    if not table.values.keys() & set(keys):
        return None, None
    for key in keys:
        if key in table.values:
            table.reference(key)
    return table.reference(keys[0]), table.reference(keys[1])


def _credentials(table: Table) -> tuple[Credentials, ...]:
    if not table.values:
        table.fail("account", "is required")
    accounts: list[Credentials] = []
    for account in table.values:
        entry = table.table(_check_name(table, account, account, NAME))
        entry.only(
            "gh",
            "docker",
            "reviews_app_client_id",
            "reviews_app_pem",
            "pull_requests_app_client_id",
            "pull_requests_app_pem",
            "issues_app_client_id",
            "issues_app_pem",
            "requests_app_client_id",
            "requests_app_pem",
            "signing",
            "reviews_app_id",
        )
        client_id, pem = _app_pair(entry, "reviews_app")
        pull_requests_client_id, pull_requests_pem = _app_pair(
            entry, "pull_requests_app"
        )
        issues_client_id, issues_pem = _app_pair(entry, "issues_app")
        requests_client_id, requests_pem = _app_pair(entry, "requests_app")
        gh = entry.reference("gh") if "gh" in entry.values else None
        if gh is not None and pull_requests_pem is not None:
            entry.fail("gh", "must not be set with the pull_requests_app keys")
        accounts.append(
            Credentials(
                account=account,
                gh=gh,
                docker=entry.reference("docker") if "docker" in entry.values else None,
                reviews_app_client_id=client_id,
                reviews_app_pem=pem,
                signing=entry.reference("signing"),
                pull_requests_app_client_id=pull_requests_client_id,
                pull_requests_app_pem=pull_requests_pem,
                issues_app_client_id=issues_client_id,
                issues_app_pem=issues_pem,
                requests_app_client_id=requests_client_id,
                requests_app_pem=requests_pem,
            )
        )
    return tuple(accounts)


def _claude(table: Table) -> Claude:
    table.only("default_profile", "profiles")
    default = table.text("default_profile")
    profiles = table.table("profiles")
    if not profiles.values:
        profiles.fail("profile", "is required")
    found: list[ClaudeProfile] = []
    for name in profiles.values:
        _check_name(profiles, name, name, NAME)
        earlier = next((p.name for p in found if p.name.lower() == name.lower()), None)
        if earlier is not None:
            profiles.fail(name, f"differs from {earlier} only in case")
        entry = profiles.table(name)
        entry.only("token", "expires")
        found.append(ClaudeProfile(name=name, token=entry.reference("token")))
    selected = find_profile(tuple(found), default)
    if selected is None:
        table.fail("default_profile", f"names no profile in {profiles.label}")
    return Claude(default_profile=selected.name, profiles=tuple(found))


def hosts(agent: dict[str, object]) -> tuple[Host, ...]:
    """Validate the host entries in the agent configuration."""
    root = Table("[agent]", agent)
    value = root.value("host")
    if not isinstance(value, list) or not value:
        root.fail("host", "must be a non-empty array of tables")
    found: list[Host] = []
    for entry in cast("list[object]", value):
        if not isinstance(entry, dict):
            root.fail("host", "must be a non-empty array of tables")
        values: dict[str, object] = entry
        table = Table("[[agent.host]]", values)
        host = _host(table)
        if any(h.name == host.name for h in found):
            table.fail("name", f"{host.name!r} is defined twice")
        found.append(host)
    return tuple(found)


_PRESSURE_LEVELS = (1, 2, 4)


def _percent(table: Table, key: str, default: int) -> int:
    if key not in table.values:
        return default
    value = table.integer(key)
    if value > _MAX_PERCENT:
        table.fail(key, "must be a positive integer of at most 100")
    return value


def _pressure_level(table: Table) -> int:
    if "max_memory_pressure_level" not in table.values:
        return 4
    value = table.integer("max_memory_pressure_level")
    if value not in _PRESSURE_LEVELS:
        why = "must be 1 (normal), 2 (warn) or 4 (critical)"
        table.fail("max_memory_pressure_level", why)
    return value


def _host(table: Table) -> Host:
    table.only(
        "name",
        "os",
        "shell",
        "account",
        "accounts",
        "tbhbdev",
        "load_limit",
        "min_memory_available_percent",
        "max_swap_used_percent",
        "max_memory_pressure_avg10",
        "max_memory_pressure_level",
        "limits_warn_only",
        "build_shims",
        "max_concurrent_runs",
        "auto_select",
        "unsandboxed",
        "proven_harnesses",
    )
    name = _check_name(table, "name", table.text("name"), _HOST_NAME)
    os = table.choice("os", OS)
    shell = table.text("shell")
    if shell not in _PROGRAMS:
        table.fail("shell", f"must be one of {', '.join(_PROGRAMS)}")
    account = _check_name(table, "account", table.text("account"), NAME)
    accounts = table.strings("accounts")
    if not all(NAME.fullmatch(a) for a in accounts):
        table.fail("accounts", f"must list names matching {NAME.pattern}")
    if len(set(accounts)) != len(accounts):
        table.fail("accounts", "must not contain duplicates")
    if account not in accounts:
        table.fail("account", "must be one of accounts")
    program = table.path("tbhbdev") if "tbhbdev" in table.values else None
    if program is not None and not program.startswith("/"):
        table.fail("tbhbdev", "must be an absolute path")
    return Host(
        name,
        os,
        shell,
        account,
        accounts,
        program,
        load_limit=table.integer("load_limit")
        if "load_limit" in table.values
        else None,
        min_memory_available_percent=_percent(
            table, "min_memory_available_percent", 20
        ),
        max_swap_used_percent=_percent(table, "max_swap_used_percent", 80),
        max_memory_pressure_avg10=_percent(table, "max_memory_pressure_avg10", 10),
        max_memory_pressure_level=_pressure_level(table),
        limits_warn_only=table.flag("limits_warn_only", default=False),
        build_shims=table.flag("build_shims", default=True),
        max_concurrent_runs=table.nonnegative(
            "max_concurrent_runs", DEFAULT_MAX_CONCURRENT_RUNS
        ),
        auto_select=table.flag("auto_select", default=False),
    )


def _check_host_accounts(settings: Settings) -> None:
    known = {c.account for c in settings.credentials}
    for host in settings.hosts:
        for account in host.accounts:
            if account not in known:
                message = (
                    f"[[agent.host]] accounts names {account}, "
                    f"which has no [agent.credentials.{account}]"
                )
                raise Invalid(message)


def bazel_base_min_age_days(agent: dict[str, object]) -> int:
    """Minimum age in days before sweeping an idle Bazel output base."""
    root = Table("[agent]", agent)
    return (
        root.integer("bazel_base_min_age_days")
        if "bazel_base_min_age_days" in agent
        else DEFAULT_BAZEL_BASE_MIN_AGE_DAYS
    )


def parse(agent: dict[str, object]) -> Settings:
    """The settings in AGENT, the user config's `[agent]` table.

    Raises:
        Invalid: A key is missing, unknown or invalid. The message names the
            table and the key.
    """
    root = Table("[agent]", agent)
    root.only(
        "launch_wait_seconds",
        "agy_timeout",
        "agy_build_timeout",
        "kill_grace_seconds",
        "max_run_minutes",
        "run_memory_mib",
        "review_memory_mib",
        "bazel_base_min_age_days",
        "sockets_dir",
        "otel",
        "sandbox",
        "codex",
        "credentials",
        "claude",
        "profiles",
        "host",
        "worker",
        # Accepted for compatibility with existing configs.
        "host_tag",
        "public_repos",
        "ssh_connect_timeout",
        "ssh_keepalive_seconds",
        "ssh_keepalive_count_max",
    )
    sandbox = _sandbox(root.table("sandbox"))
    run_memory_mib = (
        root.integer("run_memory_mib")
        if "run_memory_mib" in agent
        else DEFAULT_RUN_MEMORY_MIB
    )
    settings = Settings(
        launch_wait_seconds=root.integer("launch_wait_seconds"),
        agy_timeout_seconds=root.duration("agy_timeout"),
        kill_grace_seconds=root.integer("kill_grace_seconds"),
        max_run_minutes=(
            root.integer("max_run_minutes") if "max_run_minutes" in agent else None
        ),
        sockets_dir=root.path("sockets_dir"),
        sandbox=sandbox,
        codex=_codex(root.table("codex") if "codex" in agent else None),
        credentials=_credentials(root.table("credentials")),
        claude=_claude(root.table("claude")),
        hosts=hosts(agent),
        agy_build_timeout_seconds=root.duration("agy_build_timeout")
        if "agy_build_timeout" in agent
        else 3600,
        otel_endpoint=_otel_endpoint(root, sandbox.network_domains),
        run_memory_mib=run_memory_mib,
        review_memory_mib=root.integer("review_memory_mib")
        if "review_memory_mib" in agent
        else run_memory_mib,
        worker_path=_worker_path(root),
        bazel_base_min_age_days=bazel_base_min_age_days(agent),
        launch_profiles=_launch_profiles(
            root.table("profiles") if "profiles" in agent else None
        ),
    )
    _check_host_accounts(settings)
    return settings
