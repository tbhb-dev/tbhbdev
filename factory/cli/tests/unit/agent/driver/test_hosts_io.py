"""Exercise coordinator host selection and admission against fake tools."""

import argparse
import dataclasses
import json
from typing import TYPE_CHECKING

import pytest

from tbhbdev import secrets, telemetry, userconfig, version
from tbhbdev.agent import admission, cli_bundle, metadata, transport
from tbhbdev.agent import settings as agent_settings
from tbhbdev.agent.decisions import limits
from tbhbdev.agent.driver import hosts, startup, version_heal
from tbhbdev.agent.driver import launch as driver_launch
from tbhbdev.agent.launch import command, launcher, ship
from tbhbdev.agent.launch.decisions.metadata import Run
from tbhbdev.agent.model import Host, Invalid, Profile, Settings
from tbhbdev.install import version_check
from tbhbdev.support import ssh
from tbhbdev.testing.builders.agent import LINUX, MARKER, noop, settings
from tbhbdev.testing.builders.agent_driver import Remote, setup
from tbhbdev.testing.builders.driver_scenarios import set_clock
from tbhbdev.testing.fixtures.agent_cli_example import run_agent

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from pytest_mock import MockerFixture

pytestmark = pytest.mark.usefixtures("isolated_home")  # noqa: V107

CONFIG = settings(reference=f"{MARKER}/{MARKER}/{MARKER}")
PROG = "tbhbdev agent launch"
COMMIT = "0123456789abcdef0123456789abcdef01234567"
QUIET = "0.5 4 33554432 16777216 100 0 - -"
SCAN_TEXT = '[[rules]]\nid = "tbhb-private-canary"\n'


def forbid(*_args: object, **_kwargs: object) -> None:
    raise AssertionError


def scan_text(*_args: object, **_kwargs: object) -> str:
    return SCAN_TEXT


def zero(*_args: object, **_kwargs: object) -> int:
    return 0


def serving(config: Settings) -> Callable[[], Settings]:
    def load() -> Settings:
        return config

    return load


@pytest.fixture
def host(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture
) -> Remote:
    result = setup(tmp_path, monkeypatch)
    mocker.patch.object(agent_settings, "load", autospec=True, return_value=CONFIG)
    return result


def launch(host: Remote, *options: str, target: str | None = "example-linux") -> int:
    named = [] if target is None else ["--host", target]
    args = [
        "launch", *named, "--repo", "example-org/example-repo",
        "--model", "m", "--effort", "high", "--profile", "build", *options,
        "sample", str(host.prompt),
    ]  # fmt: skip
    return run_agent(args)


@pytest.fixture
def host_pool(host: Remote, mocker: MockerFixture) -> Remote:
    busy = dataclasses.replace(LINUX, auto_select=True, load_limit=24)
    active = dataclasses.replace(busy, name="example-active")
    idle = dataclasses.replace(busy, name="example-idle")
    laptop = dataclasses.replace(LINUX, name="example-laptop")
    mac = dataclasses.replace(CONFIG.hosts[1], auto_select=True)
    config = dataclasses.replace(CONFIG, hosts=(busy, active, idle, laptop, mac))
    mocker.patch.object(agent_settings, "load", autospec=False, new=serving(config))
    host.configure(
        limits="1.5 32 33554432 16777216 100 0 - -",
        limits_by_host={
            busy.name: "24 32 33554432 16777216 100 0 - -",
            active.name: "4 32 33554432 16777216 100 0 - -",
            laptop.name: "0.1 8 33554432 16777216 100 0 - -",
            mac.name: "0.2 8 33554432 16777216 100 0 - -",
        },
    )
    return host


def slot_probes(host: Remote) -> int:
    return sum(
        "# tbhbdev-check-slot" in str(record["args"])
        for record in host.records("ssh", limits=True)
    )


def test_a_full_named_host_is_refused_at_the_probe(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    host.configure(full_slot_hosts=["example-linux"])
    assert launch(host) == 1
    assert "example-linux: no free slot" in capsys.readouterr().err
    assert slot_probes(host) == 1
    assert host.records("ssh") == []
    assert not metadata.metadata_path("sample").exists()


@pytest.mark.parametrize("probe_rc", [0, 1, 73])
def test_a_named_host_that_is_not_full_proceeds(host: Remote, probe_rc: int) -> None:
    host.configure(slot_rc_by_host={"example-linux": probe_rc})
    assert launch(host) == 0
    assert slot_probes(host) == 1
    assert metadata.metadata_path("sample").exists()


def test_ignore_limits_skips_the_named_host_slot_check(host: Remote) -> None:
    host.configure(full_slot_hosts=["example-linux"])
    assert launch(host, "--ignore-limits") == 0
    assert slot_probes(host) == 0
    assert metadata.metadata_path("sample").exists()


def test_full_swap_with_low_pressure_launches_with_a_warning_end_to_end(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    host.configure(limits="0.5 4 12582912 6291456 8191 8167 0.4 -")
    assert launch(host) == 0
    assert "warning: example-linux: swap used 100% > 80%" in capsys.readouterr().err
    host.configure(limits="0.5 4 12582912 6291456 8191 8167 - -")
    with pytest.raises(Invalid, match="swap used 100% > 80%"):
        hosts.check_limits(CONFIG, CONFIG.hosts[0], Profile.BUILD, ignore=False)


def test_full_swap_uses_swap_in_when_pressure_is_unknown(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    config_host = CONFIG.hosts[0]
    host.configure(limits="0.5 4 12582912 6291456 100 99 - 0")
    hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=False)
    assert (
        capsys.readouterr().err == f"warning: {config_host.name}: swap used 99% > 80%\n"
    )
    host.configure(limits="0.5 4 12582912 6291456 100 99 - 5000")
    expected = (
        rf"^{config_host.name}: swap-in 5000 pages/s >= limit 1000; "
        r"swap used 99% > 80%; pass --ignore-limits to launch anyway$"
    )
    with pytest.raises(Invalid, match=expected):
        hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=False)


def test_ignore_limits_launches_warns_and_is_recorded(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    host.configure(limits="9 4 1000 900 100 0 - -")
    assert launch(host, "--ignore-limits") == 0
    assert "warning: example-linux: load 9 >= limit 4" in capsys.readouterr().err
    assert json.loads(metadata.metadata_path("sample").read_text())["ignore_limits"]
    assert metadata.load(CONFIG, "sample").ignore_limits


def limit_probes(host: Remote) -> int:
    return sum(
        "# tbhbdev-limits" in str(record["args"])
        for record in host.records("ssh", limits=True)
    )


@pytest.mark.parametrize("target", ["example-linux", None])
def test_a_host_over_its_load_limit_is_probed_once_and_the_launch_says_why(
    host: Remote, capsys: pytest.CaptureFixture[str], target: str | None
) -> None:
    over = dataclasses.replace(CONFIG.hosts[0], auto_select=True, load_limit=4)
    config = dataclasses.replace(CONFIG, hosts=(over,))
    agent_settings.load.return_value = config  # type: ignore[attr-defined]
    host.configure(limits="9 32 33554432 16777216 100 0 - -")
    assert launch(host, target=target) != 0
    assert limit_probes(host) == 1
    assert "load 9 >= limit 4" in capsys.readouterr().err


def test_a_failed_read_refuses(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    host.configure(limits_rc=1)
    assert launch(host) == 1
    assert "cannot read host limits: example-linux: remote command" in (
        capsys.readouterr().err
    )
    host.configure(limits_rc=0, limits="garbage")
    assert launch(host) == 1
    assert "cannot read host limits: unparsable output" in capsys.readouterr().err


def test_a_quiet_host_launches_without_a_warning(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    assert launch(host) == 0
    assert "warning" not in capsys.readouterr().err
    assert not json.loads(metadata.metadata_path("sample").read_text())["ignore_limits"]


def test_a_disabled_host_refuses_even_with_limit_overrides(
    host: Remote, mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    disabled = dataclasses.replace(
        CONFIG.hosts[0], max_concurrent_runs=0, limits_warn_only=True
    )

    config = dataclasses.replace(CONFIG, hosts=(disabled, *CONFIG.hosts[1:]))
    mocker.patch.object(agent_settings, "load", autospec=False, new=serving(config))
    assert launch(host, "--ignore-limits") == 1
    assert "max_concurrent_runs is 0" in capsys.readouterr().err
    assert host.records("ssh", limits=True) == []


def test_build_reservation_uses_available_memory(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    host.configure(limits="0.5 4 12582912 4194303 0 0 - -")
    assert launch(host) == 1
    assert (
        "memory available 4194303 KiB < reservation 4096 MiB" in capsys.readouterr().err
    )
    assert host.records("ssh") == []


def test_review_uses_its_own_reservation_at_the_boundary(
    host: Remote, mocker: MockerFixture
) -> None:
    config = dataclasses.replace(CONFIG, review_memory_mib=1024)
    config_host = config.hosts[0]

    mocker.patch.object(agent_settings, "load", autospec=False, new=serving(config))
    mocker.patch.object(
        launcher, "session", autospec=True, return_value=("tools", None)
    )
    host.configure(limits="0.5 4 4194304 1048575 0 0 - -")
    with pytest.raises(Invalid, match="reservation 1024 MiB"):
        hosts.check_limits(config, config_host, Profile.REVIEW, ignore=False)
    host.configure(limits="0.5 4 4194304 1048576 0 0 - -")
    assert launch(host, "--profile", "review", "--ref", "a" * 40) == 0
    with pytest.raises(Invalid, match="reservation 4096 MiB"):
        hosts.check_limits(config, config_host, Profile.BUILD, ignore=False)


def test_check_limits_runs_without_a_launch(host: Remote) -> None:
    host.configure(limits="9 4 1000 900 100 0 - -")
    config_host = CONFIG.hosts[0]
    with pytest.raises(Invalid, match="load 9"):
        hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=False)
    hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=True)


def test_check_limits_charges_only_recent_runs_and_keeps_single_run_fallback(
    host: Remote,
) -> None:
    config_host = CONFIG.hosts[0]
    reading = "0.5 4 33554432 8388608 0 0 - 0"
    refused = r"8388608 KiB.*3 \* reservation 4096 MiB.*2 recently admitted"
    for admitted in ("2 2", "2"):
        host.configure(limits=reading, admitted=admitted)
        with pytest.raises(Invalid, match=refused):
            hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=False)
    for admitted in ("2 0", "0 0", None):
        host.configure(limits=reading, admitted=admitted)
        hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=False)
    host.configure(limits="0.5 4 25165824 4194303 0 0 - -", admitted=None)
    with pytest.raises(
        Invalid, match="memory available 4194303 KiB < reservation 4096 MiB"
    ):
        hosts.check_limits(CONFIG, config_host, Profile.BUILD, ignore=False)


REAL_SHELL = transport.shell


def _stale_shell(
    mocker: MockerFixture,
    limits_reply: str = "9 4 12582912 6291456 0 0 - -",
    slot_reply: str = "",
    fail_host: str | None = None,
) -> list[tuple[str, str]]:
    head, old = "a" * 40, f"tbhbdev 0 ({'b' * 40})"
    new = f"tbhbdev 0 ({head})"
    mocker.patch.object(version, "line", autospec=True, return_value=new)
    mocker.patch.object(version_check, "latest", autospec=True, return_value=head)
    events: list[tuple[str, str]] = []

    def shell(
        s: Settings,
        t: Host,
        script: str,
        stdin: transport.Stdin | None = None,
        *,
        timeout: float = 30,
    ) -> str:
        if script.endswith("--version"):
            events.append((t.name, "version"))
            return old if fail_host in {None, t.name} else new
        if "install failed" in script:
            events.append((t.name, "install"))
            if fail_host == t.name:
                msg = "network down"
                raise ssh.TransportError(msg)
            return f"{'b' * 40} {head} ok 0.1s"
        if fail_host is not None:
            return REAL_SHELL(s, t, script, stdin, timeout=timeout)
        if "# tbhbdev-limits" in script:
            assert "agent admitted" in script
            events.append((t.name, "limits"))
            return limits_reply
        events.append((t.name, "check-slot"))
        return slot_reply

    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    return events


def test_the_refusal_names_the_host_and_the_heal_cause(
    mocker: MockerFixture,
) -> None:
    only = dataclasses.replace(LINUX, name="host-1", auto_select=True)
    config = dataclasses.replace(CONFIG, hosts=(only,))
    mocker.patch.object(agent_settings, "load", autospec=False, new=serving(config))
    _stale_shell(mocker, fail_host="host-1")
    args = argparse.Namespace(
        os=LINUX.os, ignore_limits=False, profile="build", account=None
    )
    with pytest.raises(Invalid, match=r"host limits; host-1: network down"):
        hosts.select_launch_host(config, args, 1e9)


@pytest.mark.parametrize("mismatch", [None, "version mismatch"])
def test_host_limits_refuse_when_healing_fails(
    mocker: MockerFixture, mismatch: str | None
) -> None:
    mocker.patch.object(
        version_heal,
        "heal_candidate",
        autospec=True,
        return_value=(mismatch, "network down"),
    )
    mocker.patch.object(
        transport,
        "shell",
        autospec=True,
        side_effect=AssertionError("limits probed after failed heal"),
    )
    with pytest.raises(hosts.RefusalError, match="heal failed: network down") as caught:
        hosts.check_limits(CONFIG, CONFIG.hosts[0], Profile.BUILD, ignore=True)
    detail = f"{mismatch}; " if mismatch else ""
    assert str(caught.value) == f"example-linux: {detail}heal failed: network down"
    assert caught.value.reason == "heal"
    assert caught.value.reading is None


@pytest.mark.parametrize("ticks", [[10.0], [9.0, 10.0]])
def test_rank_hosts_skips_probes_after_the_deadline(
    monkeypatch: pytest.MonkeyPatch, mocker: MockerFixture, ticks: list[float]
) -> None:
    set_clock(monkeypatch, iter(ticks).__next__)
    mocker.patch.object(
        transport,
        "shell",
        autospec=True,
        side_effect=AssertionError("probe started after deadline"),
    )
    args = argparse.Namespace(profile="build", account=None)
    assert hosts.rank_hosts(CONFIG, [LINUX], args, 10, heal=False) == ([], [], None)
    assert hosts.slot_is_full(CONFIG, LINUX, Profile.BUILD, 0) is None


@pytest.mark.parametrize("full_slot", [False, True])
def test_healing_named_host_refusal_lists_alternatives(
    host_pool: Remote, full_slot: bool
) -> None:
    host_pool.configure(limits_by_host={}, limits=QUIET)
    assert launch(host_pool) == 0
    config = agent_settings.load()
    run = metadata.load(config, "sample")
    args = argparse.Namespace(profile="build", account=None)
    if full_slot:
        host_pool.configure(full_slot_hosts=[run.host.name])
        with pytest.raises(Invalid, match="no free slot; available alternatives:"):
            hosts.check_named_host(config, args, run, 1e9)
    else:
        host_pool.configure(
            limits_by_host={run.host.name: "24 32 33554432 16777216 100 0 - -"}
        )
        with pytest.raises(
            hosts.RefusalError, match=r"load 24.*available alternatives:.*example-idle"
        ) as caught:
            hosts.check_named_host(config, args, run, 1e9)
        assert caught.value.reason == "load"
        assert caught.value.reading is not None


def test_auto_selection_warns_about_an_unfit_host(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    candidate = dataclasses.replace(LINUX, auto_select=True)
    config = dataclasses.replace(CONFIG, hosts=(candidate,))
    host.configure(unfit_hosts=[candidate.name])
    args = argparse.Namespace(
        os=LINUX.os, ignore_limits=False, profile="build", account=None
    )
    assert hosts.select_launch_host(config, args, 1e9)[0] == candidate
    assert "host fitness check failed" in capsys.readouterr().err

    args.ignore_limits = True
    with pytest.raises(Invalid, match="--ignore-limits requires --host"):
        hosts.select_launch_host(config, args, 1e9)


def test_selection_without_heal_skips_the_unreachable_and_names_each_refusal(
    mocker: MockerFixture,
) -> None:
    off = dataclasses.replace(LINUX, name="host-off")
    down = dataclasses.replace(off, name="host-down", auto_select=True)
    up = dataclasses.replace(down, name="host-up")

    def shell(_settings: Settings, t: Host, script: str, **_kw: object) -> str:
        if t.name == "host-down":
            message = "connection refused"
            raise ssh.TransportError(message)
        return "0.5 4 12582912 6291456 0 0 - -" if "# tbhbdev-limits" in script else ""

    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    mocker.patch.object(
        hosts.version_heal, "heal_candidate", autospec=True, side_effect=OSError
    )
    args = argparse.Namespace(
        os=LINUX.os, ignore_limits=False, profile="build", account=None
    )
    both = dataclasses.replace(CONFIG, hosts=(off, down, up))
    assert hosts.select_launch_host(both, args, 1e9, heal=False)[0].name == "host-up"
    few = dataclasses.replace(CONFIG, hosts=(off, down))
    refused = r"host-off: auto_select is off.*host-down"
    with pytest.raises(hosts.NoHostError, match=refused):
        hosts.select_launch_host(few, args, 1e9, heal=False)


def _ranked(
    mocker: MockerFixture,
    slots: dict[str, str | None],
    cores: dict[str, tuple[int, int]] | None = None,
) -> list[str]:
    """Rank hosts loaded 1, 2, ... in the order of SLOTS; None times out.

    CORES maps a host to its `(load, cpus)` instead of 4 CPUs at that rank.
    """
    pool = tuple(
        dataclasses.replace(LINUX, name=name, auto_select=True) for name in slots
    )
    config = dataclasses.replace(CONFIG, hosts=pool)
    head = "a" * 40
    mocker.patch.object(
        version, "line", autospec=True, return_value=f"tbhbdev 0 ({head})"
    )
    mocker.patch.object(version_check, "latest", autospec=True, return_value=head)

    def shell(
        _settings: Settings, t: Host, script: str, *_: object, **__: object
    ) -> str:
        if script.endswith("--version"):
            return f"tbhbdev 0 ({head})"
        if "# tbhbdev-limits" in script:
            load, cpus = (cores or {}).get(t.name, (1 + list(slots).index(t.name), 4))
            return f"{load} {cpus} 12582912 6291456 0 0 - -"
        if (slot := slots[t.name]) is None:
            message = "slot check timed out"
            raise ssh.TransportError(message)
        return slot

    mocker.patch.object(transport, "shell", autospec=True, side_effect=shell)
    args = argparse.Namespace(profile="build", account=None)
    ranked, _, _ = hosts.usable_hosts(config, LINUX.os, args, 1e9)
    return [entry.name for _, entry, _, _ in ranked]


def test_a_confirmed_free_slot_ranks_ahead_of_a_timed_out_check(
    mocker: MockerFixture,
) -> None:
    slots = {"host-light": None, "host-heavy": ""}
    assert _ranked(mocker, slots) == ["host-heavy", "host-light"]


def test_hosts_whose_slot_checks_all_time_out_rank_by_load(
    mocker: MockerFixture,
) -> None:
    slots: dict[str, str | None] = {"host-b": None, "host-a": None, "host-c": None}
    assert _ranked(mocker, slots) == ["host-b", "host-a", "host-c"]


def test_hosts_rank_by_load_per_core(mocker: MockerFixture) -> None:
    slots: dict[str, str | None] = {"host-small": "", "host-large": ""}
    cores = {"host-small": (6, 8), "host-large": (10, 32)}
    assert _ranked(mocker, slots, cores) == ["host-large", "host-small"]


def test_a_host_answering_full_is_absent_from_the_ranking(
    mocker: MockerFixture,
) -> None:
    slots = {"host-full": admission.SLOT_FULL, "host-slow": None, "host-free": ""}
    assert _ranked(mocker, slots) == ["host-free", "host-slow"]


@pytest.mark.parametrize(
    ("probe", "reason", "numbers"),
    [
        (
            ("9 4 12582912 6291456 100 0 1.5 -", "3 1"),
            "load",
            (9.0, 4, 6_291_456, 1.5, 1, 3),
        ),
        (
            ("0.5 4 33554432 8388608 0 0 0.2 -", "4 2"),
            "memory",
            (0.5, 4, 8_388_608, 0.2, 2, 4),
        ),
        (
            ("0.5 4 33554432 16777216 100 90 12.5 -", "2 1"),
            "pressure",
            (0.5, 4, 16_777_216, 12.5, 1, 2),
        ),
        (("garbage", None), "unreadable", None),
    ],
)
def test_refusal_records_reason_and_host_numbers(
    host: Remote,
    mocker: MockerFixture,
    probe: tuple[str, str | None],
    reason: str,
    numbers: tuple[float, int, int, float, int, int] | None,
) -> None:
    recorded: dict[str, str | int | float] = {}
    mocker.patch.object(
        telemetry, "attributes", autospec=True, side_effect=recorded.update
    )
    host.configure(limits=probe[0], admitted=probe[1])
    assert launch(host) == 1
    assert (recorded["tbhb.agent.outcome"], recorded["tbhb.agent.reason"]) == (
        "refused",
        reason,
    )
    expected: dict[str, int | float | None] = (
        {}
        if numbers is None
        else {
            f"tbhb.agent.host.{k}": v
            for k, v in limits.AdmissionReading(*numbers).to_dict().items()
        }
    )
    assert {
        k: v for k, v in recorded.items() if k.startswith("tbhb.agent.host.")
    } == expected


def test_a_named_host_marked_unfit_still_launches_with_a_warning(
    host: Remote, capsys: pytest.CaptureFixture[str]
) -> None:
    host.configure(unfit_hosts=["example-linux"])
    assert launch(host) == 0
    err = capsys.readouterr().err
    assert "warning: example-linux: host fitness check failed" in err
    assert metadata.metadata_path("sample").exists()


class Pool:
    """Two automatic hosts whose slots fill once the review lookup has run."""

    def __init__(self, mocker: MockerFixture, tmp_path: Path) -> None:
        self.brief = tmp_path / "brief.md"
        self.brief.write_text("Carry out the example.\n")
        bundle = (b"packed-cli-archive", COMMIT, "b" * 64)
        mocker.patch.object(cli_bundle, "installed", autospec=True, return_value=bundle)
        config = userconfig.path()
        config.parent.mkdir(parents=True)
        config.write_text('[scan]\nconfig = "vault/item/scan"\n')
        mocker.patch.object(secrets, "read", autospec=True, side_effect=scan_text)
        first = dataclasses.replace(LINUX, name="first", auto_select=True)
        second = dataclasses.replace(
            LINUX,
            name="second",
            account="ops",
            auto_select=True,
            max_concurrent_runs=2,
        )
        cfg = dataclasses.replace(settings(), hosts=(first, second))
        self.full: set[str] = set()
        self.filled: set[str] = {"first"}
        self.lookups: list[str] = []
        self.shipped: list[tuple[str, str]] = []
        mocker.patch.object(agent_settings, "load", autospec=False, new=serving(cfg))
        mocker.patch.object(
            driver_launch, "listing", autospec=True, side_effect=self.listing
        )
        mocker.patch.object(transport, "shell", autospec=True, side_effect=self.shell)
        mocker.patch.object(ship, "send", autospec=True, side_effect=self.send)
        mocker.patch.object(transport, "call", autospec=True, side_effect=noop)
        mocker.patch.object(startup, "poll_launch", autospec=True, side_effect=zero)
        mocker.patch.object(
            version_heal, "heal_candidate", autospec=True, side_effect=forbid
        )

    def listing(self, _repository: str, ref: str) -> str:
        self.lookups.append(ref)
        self.full |= self.filled
        return f"{COMMIT} HEAD\n"

    def shell(self, _settings: object, host: object, script: str, **_kw: object) -> str:
        name = getattr(host, "name", "")
        if script.startswith("# tbhbdev-check-slot"):
            return "full" if name in self.full else "free"
        return "1 4 33554432 16777216 100 0 - -" if name == "second" else QUIET

    def send(self, _cfg: object, host: object, *args: object) -> None:
        inputs = args[2]
        assert isinstance(inputs, transport.Inputs)
        self.shipped.append((getattr(host, "name", ""), inputs.request))

    def argv(self, *extra: str) -> list[str]:
        opts = ("--model", "example-model", "--effort", "high", "--profile", "review")
        repo = ("--repo", "example-org/example-repo")
        return [*extra, *repo, *opts, "sample", str(self.brief)]


@pytest.fixture
def pool(tmp_path: Path, mocker: MockerFixture) -> Pool:
    return Pool(mocker, tmp_path)


def test_host_filled_during_review_lookup_falls_back_to_the_next_host(
    pool: Pool,
) -> None:
    assert command.main(pool.argv(), PROG) == 0
    assert pool.lookups == ["HEAD"]
    record = metadata.load(settings(), "sample")
    assert (record.host.name, record.request.commit) == ("second", COMMIT)
    assert (record.request.account, record.request.max_concurrent_runs) == ("ops", 2)
    assert record.admission is not None
    assert record.admission.load == 1.0
    [(name, body)] = pool.shipped
    shipped = json.loads(body)
    assert (name, shipped["commit"]) == ("second", COMMIT)
    assert (shipped["account"], shipped["max_concurrent_runs"]) == ("ops", 2)


def test_fallback_exhausted_exits_3_naming_each_host_before_saving_or_shipping(
    pool: Pool, capsys: pytest.CaptureFixture[str]
) -> None:
    pool.filled = {"first", "second"}
    assert command.main(pool.argv(), PROG) == 3
    assert pool.lookups == ["HEAD"]
    err = capsys.readouterr().err
    assert "first: no free slot" in err
    assert "second: no free slot" in err
    assert not pool.shipped
    assert not metadata.metadata_path("sample").exists()


def test_named_host_filled_during_review_lookup_refuses_without_fallback(
    pool: Pool,
) -> None:
    with pytest.raises(Invalid, match="first: no free slot"):
        command.main(pool.argv("--host", "first"), PROG)
    assert not pool.shipped
    assert not metadata.metadata_path("sample").exists()


def test_a_refused_pick_with_no_other_host_reports_its_own_refusal(
    mocker: MockerFixture,
) -> None:
    refused = hosts.RefusalError("load 9 >= limit 4", reason="load", reading=None)
    mocker.patch.object(hosts, "check_named_host", autospec=True, side_effect=refused)
    args = argparse.Namespace(host=None, os=LINUX.os, account=None, profile="build")
    run = mocker.create_autospec(Run, instance=True, host=LINUX)
    with pytest.raises(hosts.NoHostError, match="load 9 >= limit 4"):
        hosts.admit_launch_host(CONFIG, args, run, 1e9)


def test_a_replacement_host_warning_is_printed(
    mocker: MockerFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    mocker.patch.object(
        hosts, "check_named_host", autospec=True, side_effect=Invalid("full")
    )
    spare = dataclasses.replace(LINUX, name="spare")
    ranked = [(0.0, spare, "warning: spare is busy", None)]
    mocker.patch.object(
        hosts, "rank_hosts", autospec=True, return_value=(ranked, [], None)
    )
    args = argparse.Namespace(host=None, os=LINUX.os, account=None, profile="build")
    run = mocker.create_autospec(Run, instance=True, host=LINUX)
    picked = hosts.admit_launch_host(CONFIG, args, run, 1e9)
    assert picked == (spare, None)
    assert "warning: spare is busy" in capsys.readouterr().err


def test_launch_with_unparsable_arguments_exits_with_the_parser_code() -> None:
    assert command.main(["--no-such-option"], PROG) == 2
