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
ARGUMENT_SPECS = yaml.safe_load(
    (ROLE / "meta/argument_specs.yml").read_text(encoding="utf-8")
)
MAIN_TASKS = yaml.safe_load((ROLE / "tasks/main.yml").read_text(encoding="utf-8"))


def _sweep_tasks() -> list[dict[str, object]]:
    return yaml.safe_load(
        (ROLE / "tasks/sweep-schedule.yml").read_text(encoding="utf-8")
    )


def _handlers() -> list[dict[str, object]]:
    return yaml.safe_load((ROLE / "handlers/main.yml").read_text(encoding="utf-8"))


def _render(name: str, **variables: object) -> str:
    environment = jinja2.Environment(
        undefined=jinja2.StrictUndefined,
        keep_trailing_newline=True,
        trim_blocks=True,
    )
    template = (ROLE / "templates" / name).read_text(encoding="utf-8")
    return environment.from_string(template).render(DEFAULTS | variables)


def _templar(**variables: object) -> Templar:
    return Templar(loader=DataLoader(), variables=DEFAULTS | variables)


def _task_by_name(tasks: list[dict[str, object]], name: str) -> dict[str, object]:
    for task in tasks:
        if task.get("name") == name:
            return task
        for key in ("block", "rescue", "always"):
            nested = task.get(key)
            if isinstance(nested, list):
                try:
                    return _task_by_name(nested, name)
                except StopIteration:
                    pass
    raise StopIteration(name)


def test_sweep_interval_default_and_argument_spec() -> None:
    assert DEFAULTS["agent_account_sweep_interval_minutes"] == 15
    option = ARGUMENT_SPECS["argument_specs"]["main"]["options"][
        "agent_account_sweep_interval_minutes"
    ]
    assert option["type"] == "int"
    assert option["default"] == 15


@pytest.mark.parametrize(
    ("home", "interval"),
    [
        ("/home/agent", 15),
        ("/srv/agent", 30),
    ],
)
def test_linux_schedule_units_render(home: str, interval: int) -> None:
    variables = {
        "agent_account_home": home,
        "agent_account_sweep_interval_minutes": interval,
    }
    service_text = _render("agent-sweep.service.j2", **variables)
    timer_text = _render("agent-sweep.timer.j2", **variables)

    service = configparser.ConfigParser(interpolation=None)
    service.read_string(service_text)
    log_path = f"{home}/.local/state/tbhbdev/agent-sweep.log"
    assert dict(service["Service"]) == {
        "type": "oneshot",
        "environment": f"PATH={home}/.local/bin:/usr/local/bin:/usr/bin:/bin",
        "execstart": f"{home}/.local/bin/tbhbdev alpha agent sweep",
        "standardoutput": f"append:{log_path}",
        "standarderror": f"append:{log_path}",
    }

    timer = configparser.ConfigParser()
    timer.read_string(timer_text)
    assert dict(timer["Timer"]) == {
        "onactivesec": "1min",
        "onunitactivesec": f"{interval}min",
        "persistent": "true",
    }
    assert dict(timer["Install"]) == {"wantedby": "timers.target"}


@pytest.mark.parametrize(
    ("home", "interval"),
    [
        ("/Users/agent", 15),
        ("/Volumes/Agent & Build/agent", 30),
    ],
)
def test_macos_schedule_plist_renders(home: str, interval: int) -> None:
    text = _render(
        "dev.tbhb.agent.sweep.plist.j2",
        agent_account_home=home,
        agent_account_sweep_interval_minutes=interval,
    )
    log_path = f"{home}/.local/state/tbhbdev/agent-sweep.log"
    assert plistlib.loads(text.encode()) == {
        "Label": "dev.tbhb.agent.sweep",
        "UserName": "agent",
        "WorkingDirectory": home,
        "ProgramArguments": [
            f"{home}/.local/bin/tbhbdev",
            "alpha",
            "agent",
            "sweep",
        ],
        "EnvironmentVariables": {
            "HOME": home,
            "PATH": (
                f"{home}/.local/bin:/opt/homebrew/bin:/usr/local/bin:"
                "/usr/bin:/bin:/usr/sbin:/sbin"
            ),
        },
        "StandardOutPath": log_path,
        "StandardErrorPath": log_path,
        "StartInterval": interval * 60,
        "RunAtLoad": True,
    }


@pytest.mark.parametrize(
    ("value", "valid"),
    [
        (15, True),
        (1, True),
        (0, False),
        (-5, False),
        (True, False),
        ("15", False),
    ],
)
def test_sweep_interval_validation(value: object, valid: bool) -> None:
    tasks = _sweep_tasks()
    assertions = tasks[0]["ansible.builtin.assert"]["that"]
    templar = _templar(agent_account_sweep_interval_minutes=value)
    results = [
        templar.evaluate_conditional(trust_as_template(expr)) for expr in assertions
    ]
    assert all(results) is valid


def test_main_includes_sweep_schedule_guarded_for_check_mode() -> None:
    includes = [
        task
        for task in MAIN_TASKS
        if task.get("ansible.builtin.include_tasks") == "sweep-schedule.yml"
    ]
    assert len(includes) == 1
    condition = includes[0]["when"]
    for check_mode, new_user in (
        (False, False),
        (False, True),
        (True, False),
        (True, True),
    ):
        templar = _templar(
            ansible_check_mode=check_mode, agent_account_new_user=new_user
        )
        expected = not (check_mode and new_user)
        assert templar.evaluate_conditional(trust_as_template(condition)) is expected


def test_linux_and_macos_installation_contracts() -> None:
    tasks = _sweep_tasks()
    handlers = _handlers()

    state_dirs = _task_by_name(
        tasks, "sweep-schedule | Create the tbhbdev state directories"
    )
    assert state_dirs["loop"] == [".local", ".local/state", ".local/state/tbhbdev"]
    assert state_dirs["ansible.builtin.file"] == {
        "path": "{{ agent_account_home }}/{{ item }}",
        "state": "directory",
        "owner": "24368",
        "group": "{{ '24368' if agent_account_primary_group == 'agent' else '33835' }}",
        "mode": "0700",
        "follow": False,
    }

    units = _task_by_name(tasks, "sweep-schedule | Install the Linux sweep user units")
    assert units["loop"] == ["agent-sweep.service", "agent-sweep.timer"]
    assert units["ansible.builtin.template"] == {
        "src": "{{ item }}.j2",
        "dest": "{{ agent_account_home }}/.config/systemd/user/{{ item }}",
        "owner": "24368",
        "group": "24368",
        "mode": "0644",
    }
    assert units["notify"] == handlers[0]["name"]

    timer = _task_by_name(tasks, "sweep-schedule | Enable and start the sweep timer")
    handler = handlers[0]
    for task in (timer, handler):
        assert task["become"] is True
        assert task["become_user"] == "agent"
        assert task["environment"] == {"XDG_RUNTIME_DIR": "/run/user/24368"}
        assert task["when"] == "not ansible_check_mode"
    assert timer["ansible.builtin.systemd_service"] == {
        "name": "agent-sweep.timer",
        "scope": "user",
        "enabled": True,
        "state": "started",
    }
    assert handler["ansible.builtin.systemd_service"] == {
        "name": "agent-sweep.timer",
        "scope": "user",
        "daemon_reload": True,
        "state": "restarted",
    }

    macos = _task_by_name(
        tasks, "sweep-schedule | Install the macOS sweep launch daemon"
    )
    assert macos["ansible.builtin.include_tasks"] == (
        "{{ role_path }}/../../tasks/launch-daemon.yml"
    )
    assert macos["vars"] == {
        "launch_daemon_label": "dev.tbhb.agent.sweep",
        "launch_daemon_source": "{{ role_path }}/templates/dev.tbhb.agent.sweep.plist.j2",
    }
    assert macos["when"] == "ansible_facts.system == 'Darwin'"


def _write_fake_crontab(bin_dir: Path, state_file: Path, log_file: Path) -> None:
    crontab = bin_dir / "crontab"
    crontab.write_text(
        f"""#!{Path(sys.executable).resolve()}
import pathlib, sys
args = sys.argv[1:]
state = pathlib.Path({str(state_file)!r})
log = pathlib.Path({str(log_file)!r})
with log.open("a", encoding="utf-8") as out:
    out.write(" ".join(args) + "\\n")
assert args[:2] == ["-u", "agent"], args
if args[2:] == ["-l"]:
    if not state.exists():
        sys.stderr.write("no crontab for agent\\n")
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


def test_legacy_agent_run_cleanup_cron_line_is_replaced(tmp_path: Path) -> None:
    tasks = _sweep_tasks()
    read_task = _task_by_name(tasks, "sweep-schedule | Read the agent crontab")
    remove_task = _task_by_name(
        tasks, "sweep-schedule | Remove legacy agent-run-cleanup cron lines"
    )
    read_script = read_task["ansible.builtin.command"]["argv"][2]
    remove_script = remove_task["ansible.builtin.command"]["argv"][2]

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    state_file = tmp_path / "crontab.txt"
    log_file = tmp_path / "calls.log"
    _write_fake_crontab(bin_dir, state_file, log_file)
    env = {"PATH": f"{bin_dir}{os.pathsep}{os.environ.get('PATH', '')}"}

    # Hand-copied cleanup line alongside an unrelated cron entry: keep the unrelated line.
    state_file.write_text(
        "*/15 * * * * /Users/agent/.local/bin/agent-run-cleanup.v5.sh >> /tmp/c.log 2>&1\n"
        "0 3 * * * /Users/agent/keep-me.sh\n",
        encoding="utf-8",
    )
    read_res = subprocess.run(
        [sys.executable, "-c", read_script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert _templar(
        agent_account_crontab={"stdout": read_res.stdout}
    ).evaluate_conditional(trust_as_template(remove_task["when"]))
    subprocess.run(
        [sys.executable, "-c", remove_script],
        input=read_res.stdout,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert (
        state_file.read_text(encoding="utf-8") == "0 3 * * * /Users/agent/keep-me.sh\n"
    )

    # Re-reading no longer triggers removal.
    read_again = subprocess.run(
        [sys.executable, "-c", read_script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert not _templar(
        agent_account_crontab={"stdout": read_again.stdout}
    ).evaluate_conditional(trust_as_template(remove_task["when"]))

    # Crontab containing only the legacy entry is removed cleanly with -r.
    state_file.write_text(
        "#Ansible: agent-run-cleanup\n"
        "*/15 * * * * /home/agent/.local/bin/agent-run-cleanup.v5.sh\n",
        encoding="utf-8",
    )
    read_only = subprocess.run(
        [sys.executable, "-c", read_script],
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    subprocess.run(
        [sys.executable, "-c", remove_script],
        input=read_only.stdout,
        env=env,
        capture_output=True,
        text=True,
        check=True,
    )
    assert not state_file.exists()


def test_host_class_check_linux_fails_without_schedule_and_passes_with_it() -> None:
    missing = sweep_check.schedule_gaps("linux-a", "Linux")
    assert missing == [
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
        service_text=service,
        timer_text=timer,
        enabled=False,
        active=True,
    ) == ["linux-a: sweep timer is not enabled"]

    wrong_service = service.replace("tbhbdev alpha agent sweep", "agent-run-cleanup.sh")
    assert sweep_check.schedule_gaps(
        "linux-a",
        "Linux",
        service_text=wrong_service,
        timer_text=timer,
        enabled=True,
        active=True,
    ) == ["linux-a: sweep service does not run tbhbdev alpha agent sweep"]


def test_host_class_check_macos_fails_without_schedule_and_passes_with_it() -> None:
    missing = sweep_check.schedule_gaps("mac-a", "Darwin")
    assert missing == [
        "mac-a: sweep launch daemon plist is missing",
        "mac-a: sweep launch daemon is not loaded",
    ]

    plist = _render("dev.tbhb.agent.sweep.plist.j2", agent_account_home="/Users/agent")
    assert (
        sweep_check.schedule_gaps(
            "mac-a",
            "Darwin",
            plist_text=plist,
            loaded=True,
        )
        == []
    )

    assert sweep_check.schedule_gaps(
        "mac-a",
        "Darwin",
        plist_text=plist,
        loaded=False,
    ) == ["mac-a: sweep launch daemon is not loaded"]

    wrong_plist = plist.replace("<string>sweep</string>", "<string>status</string>")
    assert sweep_check.schedule_gaps(
        "mac-a",
        "Darwin",
        plist_text=wrong_plist,
        loaded=True,
    ) == ["mac-a: sweep launch daemon does not run tbhbdev alpha agent sweep"]


def test_host_class_coverage_check_catches_missing_agent_host() -> None:
    hosts = {
        "linux-a": "Linux",
        "lab-a": "Linux",
        "lab-mac-a": "Darwin",
        "operator-mac-a": "Darwin",
    }
    assert sweep_check.playbook_coverage_gaps(
        hosts,
        covered_hosts={"linux-a", "lab-a"},
        role_systems={"Linux"},
    ) == [
        "lab-mac-a: no playbook applies agent_account",
        "lab-mac-a: agent_account has no sweep schedule for Darwin",
        "operator-mac-a: no playbook applies agent_account",
        "operator-mac-a: agent_account has no sweep schedule for Darwin",
    ]
    assert (
        sweep_check.playbook_coverage_gaps(
            hosts,
            covered_hosts=set(hosts),
            role_systems={"Linux", "Darwin"},
        )
        == []
    )


def test_every_unix_agent_host_class_is_covered_by_playbooks_and_role(
    tmp_path: Path,
) -> None:
    inventory_file = tmp_path / "inventory.yml"
    inventory_file.write_text(
        """\
agent_hosts:
  children:
    linux_agent_hosts:
      hosts:
        linux-a:
      children:
        lab:
          hosts:
            lab-a:
    lab_macos:
      hosts:
        lab-mac-a:
    operator_macs:
      hosts:
        operator-mac-a:
    windows:
      hosts:
        windows-a:
""",
        encoding="utf-8",
    )
    inventory = InventoryManager(loader=DataLoader(), sources=[str(inventory_file)])

    covered: set[str] = set()
    for playbook in sorted(PLAYBOOKS.glob("*.yml")):
        plays = yaml.safe_load(playbook.read_text(encoding="utf-8")) or []
        for play in plays:
            roles = [
                role.get("role") if isinstance(role, dict) else role
                for role in play.get("roles", [])
            ]
            if "agent_account" in roles:
                covered.update(host.name for host in inventory.get_hosts(play["hosts"]))

    unix_hosts = {
        host.name: "Darwin"
        if host.name
        in {
            h.name
            for group in ("lab_macos", "operator_macs")
            for h in inventory.get_hosts(group)
        }
        else "Linux"
        for host in inventory.get_hosts("agent_hosts:!windows")
    }

    tasks = _sweep_tasks()
    role_systems = {
        system
        for system in ("Linux", "Darwin")
        if any(
            task.get("when") == f"ansible_facts.system == '{system}'" for task in tasks
        )
    }

    assert sweep_check.playbook_coverage_gaps(unix_hosts, covered, role_systems) == []
