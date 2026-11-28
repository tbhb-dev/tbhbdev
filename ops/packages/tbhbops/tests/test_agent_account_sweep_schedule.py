"""Render the agent sweep schedule and verify host-class schedule checks."""

# cspell:ignore execstart onactivesec onunitactivesec wantedby standardoutput standarderror

import configparser
import os
import plistlib
import subprocess
import sys
from pathlib import Path

import jinja2
import pytest
import yaml
from ansible.inventory.manager import InventoryManager
from ansible.parsing.dataloader import DataLoader
from ansible.template import Templar, trust_as_template
from tbhbops import agent_sweep_schedule as sweep_check

ROOT = next(path for path in Path(__file__).parents if (path / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_account"
PLAYBOOKS = ROOT / "ansible/playbooks"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text(encoding="utf-8"))
SPECS = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text(encoding="utf-8"))
MAIN = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))
SWEEP = yaml.safe_load((ROLE / "tasks/sweep-schedule.yml").read_text(encoding="utf-8"))
HANDLERS = yaml.safe_load((ROLE / "handlers/main.yml").read_text(encoding="utf-8"))

INVENTORY = """\
agent_hosts:
  children:
    linux_agent_hosts:
      hosts: {linux-a: {}}
      children:
        lab:
          hosts: {lab-a: {}}
    lab_macos:
      hosts: {lab-mac-a: {}}
    operator_macs:
      hosts: {operator-mac-a: {}}
    windows:
      hosts: {windows-a: {}}
"""


def _render(name: str, **variables: object) -> str:
    env = jinja2.Environment(
        undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True
    )
    return env.from_string(
        (ROLE / "templates" / name).read_text(encoding="utf-8")
    ).render(DEFAULTS | variables)


def _templar(**variables: object) -> Templar:
    return Templar(loader=DataLoader(), variables=DEFAULTS | variables)


def _task(tasks: list[dict[str, object]], name: str) -> dict[str, object]:
    for task in tasks:
        if task.get("name") == name:
            return task
        for key in ("block", "rescue", "always"):
            if isinstance(nested := task.get(key), list):
                try:
                    return _task(nested, name)
                except StopIteration:
                    pass
    raise StopIteration(name)


def test_sweep_interval_default_and_argument_spec() -> None:
    assert DEFAULTS["agent_account_sweep_interval_minutes"] == 15
    opt = SPECS["argument_specs"]["main"]["options"][
        "agent_account_sweep_interval_minutes"
    ]
    assert (opt["type"], opt["default"]) == ("int", 15)


@pytest.mark.parametrize(
    ("home", "interval"), [("/home/agent", 15), ("/srv/agent", 30)]
)
def test_linux_schedule_units_render(home: str, interval: int) -> None:
    vars_ = {
        "agent_account_home": home,
        "agent_account_sweep_interval_minutes": interval,
    }
    service = configparser.ConfigParser(interpolation=None)
    service.read_string(_render("agent-sweep.service.j2", **vars_))
    log = f"{home}/.local/state/tbhbdev/agent-sweep.log"
    assert dict(service["Service"]) == {
        "type": "oneshot",
        "environment": f"PATH={home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "execstart": f"{home}/.local/bin/tbhbdev alpha agent sweep",
        "standardoutput": f"append:{log}",
        "standarderror": f"append:{log}",
    }
    timer = configparser.ConfigParser()
    timer.read_string(_render("agent-sweep.timer.j2", **vars_))
    assert dict(timer["Timer"]) == {
        "onactivesec": "1min",
        "onunitactivesec": f"{interval}min",
        "persistent": "true",
    }
    assert dict(timer["Install"]) == {"wantedby": "timers.target"}


@pytest.mark.parametrize(
    ("home", "interval"),
    [("/Users/agent", 15), ("/Volumes/Agent & Build/agent", 30)],
)
def test_macos_schedule_plist_renders(home: str, interval: int) -> None:
    text = _render(
        "dev.tbhb.agent.sweep.plist.j2",
        agent_account_home=home,
        agent_account_sweep_interval_minutes=interval,
    )
    log = f"{home}/.local/state/tbhbdev/agent-sweep.log"
    assert plistlib.loads(text.encode()) == {
        "Label": "dev.tbhb.agent.sweep",
        "UserName": "agent",
        "WorkingDirectory": home,
        "ProgramArguments": [f"{home}/.local/bin/tbhbdev", "alpha", "agent", "sweep"],
        "EnvironmentVariables": {
            "HOME": home,
            "PATH": f"{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin",
        },
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "StartInterval": interval * 60,
        "RunAtLoad": True,
    }


@pytest.mark.parametrize(
    ("value", "valid"),
    [(15, True), (1, True), (0, False), (-5, False), (True, False), ("15", False)],
)
def test_sweep_interval_validation(value: object, valid: bool) -> None:
    templar = _templar(agent_account_sweep_interval_minutes=value)
    checks = SWEEP[0]["ansible.builtin.assert"]["that"]
    assert (
        all(templar.evaluate_conditional(trust_as_template(e)) for e in checks) is valid
    )


def test_role_wiring_and_installation_contracts() -> None:
    [include] = [
        t
        for t in MAIN
        if t.get("ansible.builtin.include_tasks") == "sweep-schedule.yml"
    ]
    for check_mode in (False, True):
        for new_user in (False, True):
            res = _templar(
                ansible_check_mode=check_mode, agent_account_new_user=new_user
            ).evaluate_conditional(trust_as_template(include["when"]))
            assert res is not (check_mode and new_user)

    state = _task(SWEEP, "sweep-schedule | Create the tbhbdev state directories")
    assert state["loop"] == [".local", ".local/state", ".local/state/tbhbdev"]
    assert state["ansible.builtin.file"]["mode"] == "0700"

    units = _task(SWEEP, "sweep-schedule | Install the Linux sweep user units")
    assert units["loop"] == ["agent-sweep.service", "agent-sweep.timer"]
    assert units["notify"] == HANDLERS[0]["name"]

    timer = _task(SWEEP, "sweep-schedule | Enable and start the sweep timer")
    for task in (timer, HANDLERS[0]):
        assert (task["become"], task["become_user"]) == (True, "agent")
        assert task["environment"] == {"XDG_RUNTIME_DIR": "/run/user/24368"}
        assert task["when"] == "not ansible_check_mode"
    assert timer["ansible.builtin.systemd_service"]["name"] == "agent-sweep.timer"
    assert HANDLERS[0]["ansible.builtin.systemd_service"]["daemon_reload"] is True

    macos = _task(SWEEP, "sweep-schedule | Install the macOS sweep launch daemon")
    assert (
        macos["ansible.builtin.include_tasks"]
        == "{{ role_path }}/../../tasks/launch-daemon.yml"
    )
    assert macos["vars"] == {
        "launch_daemon_label": "dev.tbhb.agent.sweep",
        "launch_daemon_source": "{{ role_path }}/templates/dev.tbhb.agent.sweep.plist.j2",
    }
    assert macos["when"] == "ansible_facts.system == 'Darwin'"


def test_legacy_agent_run_cleanup_cron_line_is_replaced(tmp_path: Path) -> None:
    read_script = _task(SWEEP, "sweep-schedule | Read the agent crontab")[
        "ansible.builtin.command"
    ]["argv"][2]
    remove_task = _task(
        SWEEP, "sweep-schedule | Remove legacy agent-run-cleanup cron lines"
    )
    remove_script = remove_task["ansible.builtin.command"]["argv"][2]

    bin_dir, state_file = tmp_path / "bin", tmp_path / "crontab.txt"
    bin_dir.mkdir()
    crontab = bin_dir / "crontab"
    crontab.write_text(
        f"""#!{Path(sys.executable).resolve()}
import pathlib, sys
args, state = sys.argv[1:], pathlib.Path({str(state_file)!r})
assert args[:2] == ["-u", "agent"]
if args[2:] == ["-l"]:
    if not state.exists():
        sys.exit(1)
    sys.stdout.write(state.read_text(encoding="utf-8"))
elif args[2:] == ["-"]:
    state.write_text(sys.stdin.read(), encoding="utf-8")
elif args[2:] == ["-r"]:
    state.unlink(missing_ok=True)
else:
    sys.exit(2)
""",
        encoding="utf-8",
    )
    crontab.chmod(0o755)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}

    state_file.write_text(
        "*/15 * * * * /Users/agent/.local/bin/agent-run-cleanup.v5.sh >> /tmp/c.log 2>&1\n"
        "0 3 * * * /Users/agent/keep-me.sh\n",
        encoding="utf-8",
    )
    read = subprocess.run(
        [sys.executable, "-c", read_script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert _templar(agent_account_crontab={"stdout": read.stdout}).evaluate_conditional(
        trust_as_template(remove_task["when"])
    )
    subprocess.run(
        [sys.executable, "-c", remove_script],
        input=read.stdout,
        env=env,
        text=True,
        check=True,
    )
    assert (
        state_file.read_text(encoding="utf-8") == "0 3 * * * /Users/agent/keep-me.sh\n"
    )

    again = subprocess.run(
        [sys.executable, "-c", read_script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert not _templar(
        agent_account_crontab={"stdout": again.stdout}
    ).evaluate_conditional(trust_as_template(remove_task["when"]))

    state_file.write_text(
        "#Ansible: agent-run-cleanup\n*/15 * * * * /home/agent/.local/bin/agent-run-cleanup.v5.sh\n",
        encoding="utf-8",
    )
    only = subprocess.run(
        [sys.executable, "-c", read_script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    subprocess.run(
        [sys.executable, "-c", remove_script],
        input=only.stdout,
        env=env,
        text=True,
        check=True,
    )
    assert not state_file.exists()


def test_host_class_schedule_check_on_linux_and_macos() -> None:
    assert sweep_check.schedule_gaps("linux-a", "Linux") == [
        "linux-a: sweep service unit is missing",
        "linux-a: sweep timer unit is missing",
        "linux-a: sweep timer is not enabled",
        "linux-a: sweep timer is not active",
    ]
    service = _render("agent-sweep.service.j2", agent_account_home="/home/agent")
    timer = _render("agent-sweep.timer.j2", agent_account_home="/home/agent")
    assert (
        sweep_check.schedule_gaps(
            "linux-a",
            "Linux",
            service_text=service,
            timer_text=timer,
            enabled=True,
            active=True,
        )
        == []
    )
    assert sweep_check.schedule_gaps(
        "linux-a",
        "Linux",
        service_text=service.replace(
            "tbhbdev alpha agent sweep", "agent-run-cleanup.sh"
        ),
        timer_text=timer,
        enabled=False,
        active=True,
    ) == [
        "linux-a: sweep service does not run tbhbdev alpha agent sweep",
        "linux-a: sweep timer is not enabled",
    ]

    assert sweep_check.schedule_gaps("mac-a", "Darwin") == [
        "mac-a: sweep launch daemon plist is missing",
        "mac-a: sweep launch daemon is not loaded",
    ]
    plist = _render("dev.tbhb.agent.sweep.plist.j2", agent_account_home="/Users/agent")
    assert (
        sweep_check.schedule_gaps("mac-a", "Darwin", plist_text=plist, loaded=True)
        == []
    )
    assert sweep_check.schedule_gaps(
        "mac-a",
        "Darwin",
        plist_text=plist.replace("<string>sweep</string>", "<string>status</string>"),
        loaded=False,
    ) == [
        "mac-a: sweep launch daemon does not run tbhbdev alpha agent sweep",
        "mac-a: sweep launch daemon is not loaded",
    ]


def test_host_class_playbook_coverage_check(tmp_path: Path) -> None:
    assert sweep_check.playbook_coverage_gaps(
        {"linux-a": "Linux", "mac-a": "Darwin"},
        covered_hosts={"linux-a"},
        role_systems={"Linux"},
    ) == [
        "mac-a: no playbook applies agent_account",
        "mac-a: agent_account has no sweep schedule for Darwin",
    ]

    inv_file = tmp_path / "inventory.yml"
    inv_file.write_text(INVENTORY, encoding="utf-8")
    inv = InventoryManager(loader=DataLoader(), sources=[str(inv_file)])
    covered: set[str] = set()
    for path in sorted(PLAYBOOKS.glob("*.yml")):
        for play in yaml.safe_load(path.read_text(encoding="utf-8")) or []:
            roles = [
                r.get("role") if isinstance(r, dict) else r
                for r in play.get("roles", [])
            ]
            if "agent_account" in roles:
                covered.update(h.name for h in inv.get_hosts(play["hosts"]))
    macs = {h.name for g in ("lab_macos", "operator_macs") for h in inv.get_hosts(g)}
    unix_hosts = {
        h.name: "Darwin" if h.name in macs else "Linux"
        for h in inv.get_hosts("agent_hosts:!windows")
    }
    role_systems = {
        s
        for s in ("Linux", "Darwin")
        if any(t.get("when") == f"ansible_facts.system == '{s}'" for t in SWEEP)
    }
    assert sweep_check.playbook_coverage_gaps(unix_hosts, covered, role_systems) == []
