# SPDX-License-Identifier: Apache-2.0
# Copyright Tony Burns

"""Check how the nightly build ledger job runs on each build host platform."""

import configparser
import plistlib
import shlex
from pathlib import Path
from typing import Any

from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template

PLAYBOOKS = next(p for p in Path(__file__).parents if (p / "ansible").is_dir()) / (
    "ansible/playbooks"
)
CLI = "/srv/build tools/tbhbdev"
BUILDS = "/srv/build state/builds.jsonl"
LEDGER = "/srv/build state/ledger.jsonl"
COMMAND = [CLI, "join", "--builds", BUILDS, "--ledger", LEDGER]


def _play() -> dict[str, Any]:
    return DataLoader().load_from_file(
        str(PLAYBOOKS / "build-ledger.yml"), trusted_as_template=True
    )[0]


def _render(name: str) -> str:
    templar = Templar(
        loader=DataLoader(),
        variables=_play()["vars"]
        | {
            "build_ledger_account": "agent",
            "build_ledger_cli": CLI,
            "build_ledger_builds": BUILDS,
            "build_ledger_output": LEDGER,
        },
    )
    source = (PLAYBOOKS / "templates" / name).read_text()
    return templar.template(trust_as_template(source))


def test_linux_timer_runs_the_join_nightly_as_the_build_account() -> None:
    service = configparser.ConfigParser(interpolation=None)
    service.read_string(_render("build-ledger.service.j2"))
    assert service["Service"]["User"] == "agent"
    assert shlex.split(service["Service"]["ExecStart"].removeprefix(":")) == COMMAND
    timer = configparser.ConfigParser()
    timer.read_string((PLAYBOOKS / "templates/build-ledger.timer").read_text())
    assert timer["Timer"]["OnCalendar"] == "*-*-* 02:00:00"
    assert timer["Timer"].getboolean("Persistent")


def test_macos_daemon_runs_the_join_nightly_as_the_build_account() -> None:
    plist = plistlib.loads(_render("dev.tbhb.build-ledger.plist.j2").encode())
    assert plist["UserName"] == "agent"
    assert plist["ProgramArguments"] == COMMAND
    assert plist["StartCalendarInterval"] == {"Hour": 2, "Minute": 0}


def test_playbook_enables_the_schedule_for_the_selected_build_host() -> None:
    play = _play()
    assert play["hosts"] == "build_ledger"
    validation, linux, macos = play["tasks"]
    assert (
        "ansible_play_hosts_all | length == 1"
        in validation["ansible.builtin.assert"]["that"]
    )
    assert linux["when"] == "ansible_facts.system == 'Linux'"
    install_service, install_timer, activate = linux["block"]
    assert (
        install_service["ansible.builtin.template"]["src"] == "build-ledger.service.j2"
    )
    assert (
        install_timer["ansible.builtin.copy"]["src"] == "templates/build-ledger.timer"
    )
    assert activate["ansible.builtin.systemd_service"] == {
        "name": "build-ledger.timer",
        "daemon_reload": True,
        "enabled": True,
        "state": "started",
    }
    assert macos["when"] == "ansible_facts.system == 'Darwin'"
    assert macos["ansible.builtin.include_tasks"] == "../tasks/launch-daemon.yml"
    assert macos["vars"]["launch_daemon_label"] == "dev.tbhb.build-ledger"
