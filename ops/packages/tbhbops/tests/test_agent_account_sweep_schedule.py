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
from tbhbops import agent_sweep_schedule as check

ROOT = next(p for p in Path(__file__).parents if (p / "ansible").is_dir())
ROLE = ROOT / "ansible/roles/agent_account"
PLAYBOOKS = ROOT / "ansible/playbooks"
DEFAULTS = yaml.safe_load((ROLE / "defaults/main.yml").read_text())
SPECS = yaml.safe_load((ROLE / "meta/argument_specs.yml").read_text())
MAIN = yaml.safe_load((ROLE / "tasks/main.yml").read_text())
SWEEP = yaml.safe_load((ROLE / "tasks/sweep-schedule.yml").read_text())
HANDLERS = yaml.safe_load((ROLE / "handlers/main.yml").read_text())
INVENTORY = (
    "agent_hosts:\n  children:\n    linux_agent_hosts:\n      hosts: {linux-a: {}}\n"
    "      children:\n        lab:\n          hosts: {lab-a: {}}\n"
    "    lab_macos:\n      hosts: {lab-mac-a: {}}\n"
    "    operator_macs:\n      hosts: {operator-mac-a: {}}\n"
    "    windows:\n      hosts: {windows-a: {}}\n"
)


def _render(name: str, **variables: object) -> str:
    env = jinja2.Environment(
        undefined=jinja2.StrictUndefined, keep_trailing_newline=True, trim_blocks=True
    )
    src = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return env.from_string(src).render(DEFAULTS | variables)


def _eval(expr: str, **variables: object) -> bool:
    t = Templar(loader=DataLoader(), variables=DEFAULTS | variables)
    return t.evaluate_conditional(trust_as_template(expr))


def _task(name: str, tasks: list[dict[str, object]] = SWEEP) -> dict[str, object]:
    for task in tasks:
        if task.get("name") == name:
            return task
        if isinstance(nested := task.get("block"), list):
            try:
                return _task(name, nested)
            except StopIteration:
                pass
    raise StopIteration(name)


def test_interval_defaults_and_validation() -> None:
    assert DEFAULTS["agent_account_sweep_interval_minutes"] == 15
    opt = SPECS["argument_specs"]["main"]["options"][
        "agent_account_sweep_interval_minutes"
    ]
    assert (opt["type"], opt["default"]) == ("int", 15)
    checks = SWEEP[0]["ansible.builtin.assert"]["that"]
    for val, ok in (
        (15, True),
        (1, True),
        (0, False),
        (-5, False),
        (True, False),
        ("15", False),
    ):
        assert (
            all(_eval(e, agent_account_sweep_interval_minutes=val) for e in checks)
            is ok
        )


@pytest.mark.parametrize(("home", "iv"), [("/home/agent", 15), ("/srv/agent", 30)])
def test_linux_schedule_units_render(home: str, iv: int) -> None:
    v = {"agent_account_home": home, "agent_account_sweep_interval_minutes": iv}
    svc, tmr = (
        configparser.ConfigParser(interpolation=None),
        configparser.ConfigParser(),
    )
    svc.read_string(_render("agent-sweep.service.j2", **v))
    tmr.read_string(_render("agent-sweep.timer.j2", **v))
    log = f"{home}/.local/state/tbhbdev/agent-sweep.log"
    assert dict(svc["Service"]) == {
        "type": "oneshot",
        "environment": f"PATH={home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "execstart": f"{home}/.local/bin/tbhbdev alpha agent sweep",
        "standardoutput": f"append:{log}",
        "standarderror": f"append:{log}",
    }
    assert dict(tmr["Timer"]) == {
        "onactivesec": "1min",
        "onunitactivesec": f"{iv}min",
        "persistent": "true",
    }
    assert dict(tmr["Install"]) == {"wantedby": "timers.target"}


@pytest.mark.parametrize(
    ("home", "iv"), [("/Users/agent", 15), ("/Volumes/Agent & Build/agent", 30)]
)
def test_macos_schedule_plist_renders(home: str, iv: int) -> None:
    text = _render(
        "dev.tbhb.agent.sweep.plist.j2",
        agent_account_home=home,
        agent_account_sweep_interval_minutes=iv,
    )
    log = f"{home}/.local/state/tbhbdev/agent-sweep.log"
    path = f"{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin"
    assert plistlib.loads(text.encode()) == {
        "Label": "dev.tbhb.agent.sweep",
        "UserName": "agent",
        "WorkingDirectory": home,
        "ProgramArguments": [f"{home}/.local/bin/tbhbdev", "alpha", "agent", "sweep"],
        "EnvironmentVariables": {"HOME": home, "PATH": path},
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "StartInterval": iv * 60,
        "RunAtLoad": True,
    }


def test_role_wiring_and_installation_contracts() -> None:
    [inc] = [
        t
        for t in MAIN
        if t.get("ansible.builtin.include_tasks") == "sweep-schedule.yml"
    ]
    for cm in (False, True):
        for nu in (False, True):
            ok = _eval(inc["when"], ansible_check_mode=cm, agent_account_new_user=nu)
            assert ok is not (cm and nu)
    state = _task("sweep-schedule | Create the tbhbdev state directories")
    assert state["loop"] == [".local", ".local/state", ".local/state/tbhbdev"]
    assert state["ansible.builtin.file"]["mode"] == "0700"
    units = _task("sweep-schedule | Install the Linux sweep user units")
    assert units["loop"] == ["agent-sweep.service", "agent-sweep.timer"]
    assert units["notify"] == HANDLERS[0]["name"]
    timer = _task("sweep-schedule | Enable and start the sweep timer")
    for task in (timer, HANDLERS[0]):
        assert (task["become"], task["become_user"], task["when"]) == (
            True,
            "agent",
            "not ansible_check_mode",
        )
        assert task["environment"] == {"XDG_RUNTIME_DIR": "/run/user/24368"}
    assert timer["ansible.builtin.systemd_service"]["name"] == "agent-sweep.timer"
    assert HANDLERS[0]["ansible.builtin.systemd_service"]["daemon_reload"] is True
    macos = _task("sweep-schedule | Install the macOS sweep launch daemon")
    assert (
        macos["ansible.builtin.include_tasks"]
        == "{{ role_path }}/../../tasks/launch-daemon.yml"
    )
    assert macos["vars"]["launch_daemon_label"] == "dev.tbhb.agent.sweep"
    assert macos["when"] == "ansible_facts.system == 'Darwin'"


def test_legacy_agent_run_cleanup_cron_line_is_replaced(tmp_path: Path) -> None:
    rd = _task("sweep-schedule | Read the agent crontab")["ansible.builtin.command"][
        "argv"
    ][2]
    rm_task = _task("sweep-schedule | Remove legacy agent-run-cleanup cron lines")
    rm = rm_task["ansible.builtin.command"]["argv"][2]
    bin_dir, state = tmp_path / "bin", tmp_path / "crontab.txt"
    bin_dir.mkdir()
    cron = bin_dir / "crontab"
    cron.write_text(
        f"#!{Path(sys.executable).resolve()}\n"
        f"import pathlib, sys\na, s = sys.argv[1:], pathlib.Path({str(state)!r})\n"
        'assert a[:2] == ["-u", "agent"]\n'
        'if a[2:] == ["-l"]: sys.exit(1) if not s.exists() else sys.stdout.write(s.read_text())\n'
        'elif a[2:] == ["-"]: s.write_text(sys.stdin.read())\n'
        'elif a[2:] == ["-r"]: s.unlink(missing_ok=True)\n'
        "else: sys.exit(2)\n"
    )
    cron.chmod(0o755)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}

    def run(script: str, stdin: str | None = None) -> str:
        cmd = [sys.executable, "-c", script]
        return subprocess.run(
            cmd, input=stdin, env=env, capture_output=True, text=True, check=True
        ).stdout

    state.write_text(
        "*/15 * * * * /Users/agent/.local/bin/agent-run-cleanup.v5.sh >> /tmp/c.log 2>&1\n"
        "0 3 * * * /Users/agent/keep-me.sh\n"
    )
    cur = run(rd)
    assert _eval(rm_task["when"], agent_account_crontab={"stdout": cur})
    run(rm, cur)
    assert state.read_text() == "0 3 * * * /Users/agent/keep-me.sh\n"
    assert not _eval(rm_task["when"], agent_account_crontab={"stdout": run(rd)})

    state.write_text(
        "#Ansible: agent-run-cleanup\n*/15 * * * * /home/agent/agent-run-cleanup.v5.sh\n"
    )
    run(rm, run(rd))
    assert not state.exists()


def test_host_class_schedule_check_on_linux_and_macos() -> None:
    assert check.schedule_gaps("linux-a", "Linux") == [
        "linux-a: sweep service unit is missing",
        "linux-a: sweep timer unit is missing",
        "linux-a: sweep timer is not enabled",
        "linux-a: sweep timer is not active",
    ]
    svc = _render("agent-sweep.service.j2", agent_account_home="/home/agent")
    tmr = _render("agent-sweep.timer.j2", agent_account_home="/home/agent")
    assert (
        check.schedule_gaps(
            "linux-a",
            "Linux",
            service_text=svc,
            timer_text=tmr,
            enabled=True,
            active=True,
        )
        == []
    )
    bad_svc = svc.replace("tbhbdev alpha agent sweep", "agent-run-cleanup.sh")
    assert check.schedule_gaps(
        "linux-a",
        "Linux",
        service_text=bad_svc,
        timer_text=tmr,
        enabled=False,
        active=True,
    ) == [
        "linux-a: sweep service lacks tbhbdev alpha agent sweep",
        "linux-a: sweep timer is not enabled",
    ]
    assert check.schedule_gaps("mac-a", "Darwin") == [
        "mac-a: sweep launch daemon plist is missing",
        "mac-a: sweep launch daemon is not loaded",
    ]
    plist = _render("dev.tbhb.agent.sweep.plist.j2", agent_account_home="/Users/agent")
    assert check.schedule_gaps("mac-a", "Darwin", plist_text=plist, loaded=True) == []
    bad_plist = plist.replace("<string>sweep</string>", "<string>status</string>")
    assert check.schedule_gaps(
        "mac-a", "Darwin", plist_text=bad_plist, loaded=False
    ) == [
        "mac-a: sweep daemon lacks tbhbdev alpha agent sweep",
        "mac-a: sweep launch daemon is not loaded",
    ]


def test_host_class_playbook_coverage_check(tmp_path: Path) -> None:
    assert check.playbook_coverage_gaps(
        {"linux-a": "Linux", "mac-a": "Darwin"}, {"linux-a"}, {"Linux"}
    ) == [
        "mac-a: no playbook applies agent_account",
        "mac-a: no sweep schedule for Darwin",
    ]

    inv_file = tmp_path / "inventory.yml"
    inv_file.write_text(INVENTORY)
    inv = InventoryManager(loader=DataLoader(), sources=[str(inv_file)])
    covered = {
        h.name
        for p in sorted(PLAYBOOKS.glob("*.yml"))
        for play in yaml.safe_load(p.read_text()) or []
        if "agent_account"
        in [r.get("role") if isinstance(r, dict) else r for r in play.get("roles", [])]
        for h in inv.get_hosts(play["hosts"])
    }
    macs = {h.name for g in ("lab_macos", "operator_macs") for h in inv.get_hosts(g)}
    hosts = {
        h.name: "Darwin" if h.name in macs else "Linux"
        for h in inv.get_hosts("agent_hosts:!windows")
    }
    systems = {
        s
        for s in ("Linux", "Darwin")
        if any(t.get("when") == f"ansible_facts.system == '{s}'" for t in SWEEP)
    }
    assert check.playbook_coverage_gaps(hosts, covered, systems) == []
