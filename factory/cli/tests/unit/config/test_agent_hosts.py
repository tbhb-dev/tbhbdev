"""Agent config `[[host]]` entries, the host limits and the sandbox host options."""

import copy
from typing import cast

import pytest

from tbhbdev.config import agent as config
from tbhbdev.support.model import OS, Afakt, Host, Invalid
from tbhbdev.testing.builders.agent_table import (
    GOOD,
    GOOD_ACCOUNT,
    PATHS,
    edited,
)
lazy from tbhbdev.support.json import Json


def refused(table: Json) -> str:
    with pytest.raises(Invalid) as caught:
        config.parse(table)
    return str(caught.value)


def test_credentials_is_not_a_host_key() -> None:
    table = edited("host", 0, "credentials", value="connect")
    assert refused(table) == "[[agent.host]] credentials not recognized"


@pytest.mark.parametrize("value", [[], 5, "x", [5], ["x"], [None]])
def test_host_must_be_a_non_empty_array_of_tables(value: object) -> None:
    assert refused(edited("host", value=value)) == (
        "[agent] host must be a non-empty array of tables"
    )


def test_hosts_keep_their_order_and_refuse_a_repeated_name() -> None:
    second = {**cast("Json", cast("list[object]", GOOD["host"])[0]), "name": "other"}
    first = cast("list[object]", GOOD["host"])[0]
    table = edited("host", value=[first, second])
    assert [h.name for h in config.parse(table).hosts] == ["example-linux", "other"]
    table = edited("host", value=[first, first])
    assert refused(table) == "[[agent.host]] name 'example-linux' is defined twice"


def test_a_host_may_run_on_macos_with_a_dotted_name() -> None:
    first = cast("Json", cast("list[object]", GOOD["host"])[0])
    table = edited(
        "host",
        value=[{**first, "name": "example.mac-1", "os": "macos", "shell": "zsh"}],
    )
    host = config.parse(table).hosts[0]
    assert (host.name, host.os, host.shell) == (
        "example.mac-1",
        OS.MACOS,
        "zsh",
    )


def test_name_limits() -> None:
    first = cast("Json", cast("list[object]", GOOD["host"])[0])
    table = edited(
        "host",
        value=[
            {**first, "name": "a" * 63, "account": "b" * 64, "accounts": ["b" * 64]}
        ],
    )
    table["credentials"] = {"b" * 64: GOOD_ACCOUNT}
    host = config.parse(table).hosts[0]
    assert (len(host.name), len(host.account)) == (63, 64)


@pytest.mark.parametrize("shell", ["bash", "zsh"])
def test_a_host_runs_bash_or_zsh(shell: str) -> None:
    assert config.parse(edited("host", 0, "shell", value=shell)).hosts[0].shell == shell


@pytest.mark.parametrize(
    "name",
    [
        "a",
        "0",
        "a-b",
        "a.b",
        "a.b.c",
        "example.tail-1234.ts.net",
        "a-b.c-d",
        "9.9",
        "a" * 63,
        f"{'a' * 30}.{'b' * 32}",
    ],
)
def test_host_names_are_dot_separated_labels(name: str) -> None:
    table = edited("host", 0, "name", value=name)
    assert config.parse(table).hosts[0].name == name


def test_a_host_may_list_accounts_that_have_credentials() -> None:
    table = edited("host", 0, "accounts", value=["agent", "ops"])
    table["credentials"] = {"agent": GOOD_ACCOUNT, "ops": GOOD_ACCOUNT}
    assert config.parse(table).hosts[0].accounts == ("agent", "ops")


def test_every_host_account_needs_credentials() -> None:
    first = cast("Json", cast("list[object]", GOOD["host"])[0])
    second = {**first, "name": "other", "account": "ops", "accounts": ["ops", "more"]}
    table = edited("host", value=[first, second])
    assert refused(table) == (
        "[[agent.host]] accounts names ops, which has no [agent.credentials.ops]"
    )
    table["credentials"] = {"agent": GOOD_ACCOUNT, "ops": GOOD_ACCOUNT}
    assert refused(table) == (
        "[[agent.host]] accounts names more, which has no [agent.credentials.more]"
    )


@pytest.mark.parametrize(
    ("key", "value", "valid"),
    [
        ("host_path", ["/opt/example/bin"], True),
        ("host_path", ["relative"], False),
        ("host_path", ["/"], False),
        ("host_path", ["/opt/../bin"], False),
        ("host_path", [], False),
        ("network_domains", [], True),
        ("network_domains", ["api.github.com"], True),
        ("network_domains", ["*.github.com"], False),
        ("network_domains", ["https://github.com"], False),
        ("network_domains", ["github.com:443"], False),
        ("network_domains", [""], False),
        ("network_domains", "github.com", False),
    ],
)
def test_host_and_network_options(key: str, value: object, valid: bool) -> None:
    data = copy.deepcopy(GOOD)
    sandbox = cast("Json", data["sandbox"])
    sandbox[key] = value
    if valid:
        result = config.parse(data)
        assert getattr(result.sandbox, key) == (
            tuple(value) if isinstance(value, list) else value
        )
    else:
        with pytest.raises(Invalid, match=key):
            config.parse(data)


@pytest.mark.parametrize(
    ("key", "value", "why"),
    [
        ("host_path", ["relative"], "must contain absolute paths only"),
        (
            "network_domains",
            ["*.example.com"],
            "must contain exact host names without wildcards",
        ),
    ],
)
def test_execution_options_name_the_invalid_path(
    key: str, value: object, why: str
) -> None:
    data = copy.deepcopy(GOOD)
    cast("Json", data["sandbox"])[key] = value
    with pytest.raises(Invalid) as caught:
        config.parse(data)
    assert str(caught.value) == f"[agent.sandbox] {key} {why}"


@pytest.mark.parametrize(
    "program", [None, "/example/bin/tbhbdev", "relative", "/a/../b", "/a\x00b"]
)
def test_host_tbhbdev_path(program: str | None) -> None:
    value = copy.deepcopy(GOOD)
    hosts = cast("list[Json]", value["host"])
    if program is not None:
        hosts[0]["tbhbdev"] = program
    if program in (None, "/example/bin/tbhbdev"):
        assert config.parse(value).hosts[0].tbhbdev == program
    else:
        with pytest.raises(Invalid) as caught:
            config.parse(value)
        why = "must be an absolute path" if program == "relative" else PATHS
        assert str(caught.value) == f"[[agent.host]] tbhbdev {why}"


def limits_host(**changes: object) -> Host:
    host = cast("list[Json]", GOOD["host"])[0]
    return config.hosts({"host": [host | changes]})[0]


def test_host_limits_default_and_set() -> None:
    host = limits_host()
    assert (host.load_limit, host.min_memory_available_percent) == (None, 20)
    assert (host.max_swap_used_percent, host.limits_warn_only) == (80, False)
    assert host.max_concurrent_runs == 3
    assert (host.max_memory_pressure_avg10, host.max_memory_pressure_level) == (10, 4)
    host = limits_host(max_memory_pressure_avg10=25, max_memory_pressure_level=2)
    assert (host.max_memory_pressure_avg10, host.max_memory_pressure_level) == (25, 2)
    host = limits_host(
        load_limit=24,
        min_memory_available_percent=30,
        max_swap_used_percent=50,
        limits_warn_only=True,
        max_concurrent_runs=0,
    )
    assert (host.load_limit, host.min_memory_available_percent) == (24, 30)
    assert (host.max_swap_used_percent, host.limits_warn_only) == (50, True)
    assert host.max_concurrent_runs == 0


AFAKT: Json = {
    "socket": "/example/afakt.sock",
    "worker": "example",
    "image": f"sha256:{'a' * 64}",
    "llm_profiles": {"codex": "example-codex", "primary": "example-claude"},
}


def test_a_host_may_send_its_runs_to_afakt() -> None:
    assert config.parse(GOOD).hosts[0].afakt is None
    table = edited("host", 0, "afakt", value=AFAKT)
    assert config.parse(table).hosts[0].afakt == Afakt(
        socket="/example/afakt.sock",
        worker="example",
        image=f"sha256:{'a' * 64}",
        llm_profiles=(("codex", "example-codex"), ("primary", "example-claude")),
    )


@pytest.mark.parametrize(
    ("key", "value", "why"),
    [
        ("socket", "afakt.sock", "] socket must be an absolute path"),
        ("worker", " ", "] worker must be a non-blank string"),
        ("image", "latest", "] image must match sha256:[0-9a-f]{64}"),
        ("image", f"sha256:{'a' * 63}", "] image must match sha256:[0-9a-f]{64}"),
        ("other", 1, "] other not recognized"),
        ("llm_profiles", {"primary": "x"}, ".llm_profiles] codex is required"),
        (
            "llm_profiles",
            {"codex": "x"},
            "] llm_profiles must name at least one Claude source",
        ),
        (
            "llm_profiles",
            {"codex": "x", "primary": ""},
            ".llm_profiles] primary must be a non-blank string",
        ),
        (
            "llm_profiles",
            {"codex": "x", "primary": "y", "other": "z"},
            ".llm_profiles] other names no profile in [agent.claude.profiles]",
        ),
    ],
)
def test_the_afakt_table_refuses_bad_values(key: str, value: object, why: str) -> None:
    table = edited("host", 0, "afakt", value=AFAKT | {key: value})
    assert refused(table) == f"[agent.host.afakt{why}"


def test_the_host_for_afakt_is_the_only_one_and_never_selected() -> None:
    first = cast("Json", cast("list[object]", GOOD["host"])[0]) | {"afakt": AFAKT}
    assert refused(edited("host", value=[first | {"auto_select": True}])) == (
        "[[agent.host]] auto_select must not be true for a host with an afakt table"
    )
    assert refused(edited("host", value=[first, first | {"name": "other"}])) == (
        "[[agent.host]] afakt is allowed for one host only"
    )


def test_max_swap_in_pages_per_second_is_refused_as_unknown() -> None:
    with pytest.raises(Invalid, match=r"max_swap_in_pages_per_second not recognized"):
        limits_host(max_swap_in_pages_per_second=1000)


def test_host_builds_shims_by_default() -> None:
    assert limits_host().build_shims is True


def test_hosts_opt_in_to_automatic_selection() -> None:
    assert not limits_host().auto_select
    assert limits_host(auto_select=True).auto_select


@pytest.mark.parametrize("value", [True, False])
def test_host_shim_setting(value: bool) -> None:
    assert limits_host(build_shims=value).build_shims is value


@pytest.mark.parametrize(
    ("key", "value", "why"),
    [
        ("load_limit", 0, "must be a positive integer"),
        ("min_memory_available_percent", 101, "at most 100"),
        ("max_swap_used_percent", 0, "must be a positive integer"),
        ("max_memory_pressure_avg10", 101, "at most 100"),
        ("max_memory_pressure_avg10", 0, "must be a positive integer"),
        ("max_memory_pressure_level", 3, "must be 1 \\(normal\\)"),
        ("max_memory_pressure_level", "x", "must be a positive integer"),
        ("limits_warn_only", "yes", "must be true or false"),
        ("auto_select", "yes", "must be true or false"),
        ("build_shims", "yes", "must be true or false"),
        ("max_concurrent_runs", -1, "must be a non-negative integer"),
        ("max_concurrent_runs", False, "must be a non-negative integer"),
    ],
)
def test_host_limits_refuse_bad_values(key: str, value: object, why: str) -> None:
    with pytest.raises(Invalid, match=why):
        limits_host(**{key: value})


@pytest.mark.parametrize(
    ("overrides", "expected"),
    [
        (dict[str, object](), (4096, 4096)),
        ({"run_memory_mib": 3072}, (3072, 3072)),
        ({"review_memory_mib": 1024}, (4096, 1024)),
        ({"run_memory_mib": 3072, "review_memory_mib": 1024}, (3072, 1024)),
    ],
)
def test_profile_memory_reservations(
    overrides: Json, expected: tuple[int, int]
) -> None:
    settings = config.parse(GOOD | overrides)
    assert (settings.run_memory_mib, settings.review_memory_mib) == expected


@pytest.mark.parametrize("key", ["run_memory_mib", "review_memory_mib"])
def test_profile_memory_reservations_must_be_positive(key: str) -> None:
    with pytest.raises(Invalid, match=rf"{key} must be a positive integer"):
        config.parse(GOOD | {key: 0})
