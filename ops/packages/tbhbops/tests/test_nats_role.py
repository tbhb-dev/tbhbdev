"""Keep the NATS role a pinned release under a supervised, drained restart."""

from pathlib import Path
from types import SimpleNamespace

import pytest
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

ANSIBLE = next(
    path / "ansible"
    for path in Path(__file__).parents
    if (path / "ansible" / "roles").is_dir()
)
ROLE = ANSIBLE / "roles" / "nats"
LOADER = DataLoader()


def _tasks(name: str) -> dict:
    return {
        task["name"]: task
        for task in LOADER.load_from_file(
            str(ROLE / "tasks" / name), trusted_as_template=True
        )
    }


MAIN = _tasks("main.yml")
RESTART = _tasks("restart.yml")
ROLE_VARS = LOADER.load_from_file(str(ROLE / "vars/main.yml"), trusted_as_template=True)
ROLE_DEFAULTS = LOADER.load_from_file(
    str(ROLE / "defaults/main.yml"), trusted_as_template=True
)


def _templar(**variables: object) -> Templar:
    return Templar(loader=LOADER, variables=variables)


def _render(text: str, **overrides: object) -> object:
    variables = {
        "ansible_managed": "managed",
        **ROLE_DEFAULTS,
        **ROLE_VARS,
        **overrides,
    }
    return _templar(**variables).template(trust_as_template(text))


def test_the_unit_runs_as_the_service_account_with_the_design_limits() -> None:
    unit = str(_render((ROLE / "templates/nats.service.j2").read_text()))
    assert "User=nats\n" in unit
    assert "KillSignal=SIGUSR2\n" in unit
    assert "TimeoutStopSec=160s\n" in unit
    for line in ("MemoryMax=4G", "CPUWeight=200", "IOWeight=200"):
        assert f"{line}\n" in unit


def test_the_config_is_private_and_checked_before_it_is_installed() -> None:
    task = MAIN["Render the server config"]
    template = task["ansible.builtin.template"]
    assert template["mode"] == "0640"
    assert (template["owner"], template["group"]) == ("root", "{{ nats_user }}")
    assert _render(template["validate"]) == "/usr/local/bin/nats-server -t -c %s"
    assert task["no_log"] is True
    assert template["src"] == "{{ role_path }}/../../../apps/nats/nats.conf.j2"


@pytest.mark.parametrize("platform", sorted(ROLE_VARS["nats_archive_sha256"]))
def test_each_archive_is_checked_against_its_pinned_checksum(platform: str) -> None:
    get_url = MAIN["Download the pinned release"]["ansible.builtin.get_url"]
    pin = ROLE_VARS["nats_archive_sha256"][platform]
    assert _render(get_url["checksum"], nats_platform=platform) == f"sha256:{pin}"
    assert _render(get_url["url"], nats_platform=platform).endswith(
        f"/v2.15.3/nats-server-v2.15.3-{platform}.tar.gz"
    )


def test_a_changed_binary_or_config_restarts_the_server() -> None:
    for name in ("Install the server binary", "Render the server config"):
        assert MAIN[name]["notify"] == "Restart NATS"


def test_the_restart_waits_for_the_old_process_when_the_stop_command_returns_early() -> (
    None
):
    names = list(RESTART)
    signal, wait, start, health = (
        names.index(f"restart | {step}")
        for step in (
            "Put the old server in lame duck mode",
            "Wait for the old server to exit",
            "Start the server",
            "Check the server health",
        )
    )
    assert signal < wait < start < health
    old = SimpleNamespace(stdout_lines=["4242"])
    task = RESTART[names[wait]]
    assert _render(task["ansible.builtin.command"]["argv"][-1], nats_old=old) == "4242"
    # The old process is still there while kill -0 succeeds, so the task keeps waiting.
    until = task["until"]
    assert (
        _templar(nats_old_alive=SimpleNamespace(rc=0)).evaluate_expression(until)
        is False
    )
    assert _templar(nats_old_alive=SimpleNamespace(rc=1)).evaluate_expression(until)
    assert int(_render(task["retries"])) * task["delay"] >= 130
    assert task["failed_when"] == "nats_old_alive.rc == 0"
